"""Session injection in the approved order.

System prompt: 1 global rules -> (2 permissions: host interception, not text) -> 3 agent prompt
-> 4 tools and skills list.
User message: 5 <plan> (full) + <inputs> (paths + short notes) -> 6 <deliverable_X>
(spec description + schema summary) -> 7 <rework> (round 2+ only, "only change these").
Knowledge is not injected; a global rule explains where it is and when to read it.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

from backend.workflow import layout
from backend.workflow.access import node_uses_run_checklist
from backend.workflow.config import (
    ConfigError,
    Node,
    Spec,
    agent_bound_spec,
    assemble_rule_prompt,
    TERMINALS,
    inject_when_matches,
    load_global_rules,
    load_rule,
    load_spec,
    merged_rules_policy,
    package_template_vars,
    parse_usage_rules,
    render_package_text,
    resolve_spec_path,
    rule_skipped,
    rule_trim_ids,
)

MAX_SCHEMA_SUMMARY = 4000


def read_feedback(path: Path) -> str:
    text = path.read_text(encoding="utf-8")
    return re.sub(r"^<!-- source: [^\n]* -->\n", "", text, count=1)


def _section(name: str, body: str) -> str:
    return f"<{name}>\n{body.strip()}\n</{name}>"


def schema_summary(schema: dict | None) -> str:
    if not schema:
        return ""

    def walk(node: dict, path: str, out: list[str], depth: int) -> None:
        if depth > 6 or not isinstance(node, dict):
            return
        typ = node.get("type", "")
        req = set(node.get("required") or [])
        desc = node.get("description", "")
        out.append(f"- {path or '(根)'}: {typ}{'；' + desc if desc else ''}")
        for key, child in (node.get("properties") or {}).items():
            mark = "（必填）" if key in req else ""
            walk(child, f"{path}.{key}{mark}" if path else f"{key}{mark}", out, depth + 1)
        if isinstance(node.get("items"), dict):
            walk(node["items"], f"{path}[]", out, depth + 1)

    lines: list[str] = []
    walk(schema, "", lines, 0)
    text = "\n".join(lines)
    return text[:MAX_SCHEMA_SUMMARY]


REDO_RULE_EXECUTOR = ("凡是你自己能在本节点修正的问题，不得报告 blocked，也不得请求回溯上游；"
                      "只有满足上面判据时才用 redo_upstream，并给出证据。")
REDO_RULE_REVIEWER = "不满足判据的回溯请求一律 reject；符合判据才用 approve_redo_upstream。"


def redo_policy(node: Node, specs: dict[str, Spec], targets: dict[str, list[str]], can_terminate: bool) -> str:
    """<redo_policy> from the produced specs' ``upstream`` sections (WORKFLOW_DESIGN §4)."""
    criteria, not_up = [], []
    for prod in node.produces:
        spec = specs.get(prod.spec)
        if spec is None:
            continue
        criteria += [c for c in spec.upstream.criteria if c not in criteria]
        not_up += [c for c in spec.upstream.not_upstream if c not in not_up]
    if not targets:
        return "本节点不能请求回溯上游（没有可回溯的上游节点）。" + ("问题都在本节点内解决。" if can_terminate else "")
    lines = ["可回溯的上游节点及其交付物：" + "；".join(f"{n}（{', '.join(p)}）" for n, p in targets.items())]
    if criteria:
        lines.append("允许回溯的判据：\n" + "\n".join(f"- {c}" for c in criteria))
    else:
        lines.append("允许回溯的判据：上游交付物有错误或缺失，且本节点无法从资料自行确定。")
    if not_up:
        lines.append("不属于回溯的情况（本节点自行处理）：\n" + "\n".join(f"- {c}" for c in not_up))
    lines.append(REDO_RULE_EXECUTOR if can_terminate else REDO_RULE_REVIEWER)
    return "\n\n".join(lines)


def redo_reason_text(redo: dict) -> str:
    return (f"本节点因下游 {redo.get('requested_by')} 的回溯请求而重做（已获审核批准）。\n"
            f"- 交付物：{redo.get('artifact')}；字段：{redo.get('field')}\n- 证据：{redo.get('evidence')}\n"
            f"- 要求的修改：{redo.get('requested_change')}\n上一版产物保留在原位置（只读），本次写新版本。")



def render_route_state(agent: str, context: dict | None) -> str:
    """Short orchestrator routing state from the previous role submit. No body."""
    if agent != "orchestrator":
        return ""
    last = (context or {}).get("last") or {}
    if not isinstance(last, dict):
        return ""
    prev_agent = ""
    prev: dict[str, Any] | None = None
    for name, rec in last.items():
        if name == "orchestrator" or not isinstance(rec, dict):
            continue
        prev_agent, prev = str(name), rec
    if not prev:
        return ""
    payload: dict[str, Any] = {"agent": prev_agent}
    if prev.get("status"):
        payload["status"] = prev["status"]
    if prev.get("verdict"):
        payload["verdict"] = prev["verdict"]
    artifacts = prev.get("artifacts")
    if not artifacts and prev.get("artifact"):
        artifacts = prev["artifact"]
    if artifacts:
        payload["artifacts"] = artifacts
    if prev.get("submitted_at"):
        payload["submitted_at"] = prev["submitted_at"]
    digest = prev.get("outputs_digest") or (context or {}).get("outputs_digest")
    if digest:
        payload["outputs_digest"] = digest
    return _section("route_state", json.dumps(payload, ensure_ascii=False, indent=2))


# T1-04 only: host lists the upload files (directory is not listable) for executor + reviewer.
KNOWLEDGE_INPUT_NODES = frozenset({"bom-extract-04"})
KNOWLEDGE_INPUT_AGENTS = frozenset({"executor", "reviewer"})


def knowledge_input_files(root: Path) -> list[str]:
    """Repo-relative readable upload files: the PathGuard allowlist minus the notes store."""
    out: list[str] = []
    for raw in layout.bom_extract_knowledge_read_paths(root):
        path = Path(raw)
        if path.name == layout.KNOWLEDGE_NOTES_NAME:
            continue  # notes are injected by the host below, not a reading target
        try:
            out.append(path.relative_to(root).as_posix())
        except ValueError:
            out.append(str(path))
    return out


def render_knowledge_inputs(root: Path) -> str:
    """``<inputs>`` body: fixed upload dir, host-listed files, optional per-file upload note."""
    inputs_rel = layout.KNOWLEDGE_INPUTS.as_posix()
    notes = layout.knowledge_upload_notes(root)
    lines = [f"上传资料都在 `{inputs_rel}/` 里（只读）。该目录不能 ls/find/grep 列出；"
             "下面是宿主列出的全部可读文件，直接用 read 打开："]
    files = knowledge_input_files(root)
    if not files:
        lines.append("- （宿主未找到可读文件）")
    for rel in files:
        lines.append(f"- `{rel}`")
        key = rel[len(inputs_rel) + 1:] if rel.startswith(inputs_rel + "/") else Path(rel).name
        note = notes.get(key)
        if note:
            lines.append("  上传注释：")
            lines.extend(f"    {line.rstrip()}" for line in note.splitlines() if line.strip())
    lines.append("长文一次读不完时，用 read 的 offset/limit 分段续读到文末。")
    return "\n".join(lines)


def render_previous_blocked(root: Path, node: Node, agent: str, attempt: int, context: dict | None) -> str:
    """Executor re-dispatch after its own ``blocked``: carry the reason and the readable files."""
    if node.id not in KNOWLEDGE_INPUT_NODES or agent != "executor" or attempt <= 1:
        return ""
    last = ((context or {}).get("last") or {}).get("executor")
    if not isinstance(last, dict) or last.get("status") != "blocked":
        return ""
    reason = str(last.get("reason") or "").strip() or "（未写理由）"
    files = "、".join(f"`{rel}`" for rel in knowledge_input_files(root)) or "（见 `<inputs>`）"
    body = [
        "上一轮你提交了 blocked，理由：",
        reason,
        "",
        f"可读的上传资料：{files}（直接 read，长文用 offset 续读）。",
        "提交 blocked 或空 claims 前必须先 read 过原文；本节点 executor 的 blocked 只能回到编排者一次，再次 blocked 节点即失败。",
    ]
    return _section("previous_blocked", "\n".join(body))


def _skill_prompt_path(skill: str) -> tuple[str, str]:
    """Resolve a ``tools.skills`` entry to (repo-rel SKILL.md path, display name).

    Short names map to ``harness/tools/skills/<name>/SKILL.md``. Entries with ``/``
    or starting with ``.`` are treated as repo-root-relative paths: a ``SKILL.md``
    file, or a directory that contains one.
    """
    raw = (skill or "").strip()
    if not raw:
        return "harness/tools/skills/?/SKILL.md", "?"
    if "/" in raw or raw.startswith("."):
        rel = Path(raw)
        if rel.name != "SKILL.md":
            rel = rel / "SKILL.md"
        return rel.as_posix(), rel.parent.name
    return f"harness/tools/skills/{raw}/SKILL.md", raw



def _plugin_skill_entries(root: Path, tools) -> list[str]:
    """Repo-rel SKILL.md paths contributed by tools.plugins (Claude layout)."""
    if not getattr(tools, "plugins", None):
        return []
    from harness.tools.claude_plugin import resolve_plugins

    paths: list[str] = []
    seen: set[str] = set()
    for plugin in resolve_plugins(root, list(tools.plugins)):
        for rel in plugin.skill_paths:
            if rel not in seen:
                seen.add(rel)
                paths.append(rel)
    return paths


def _effective_skill_entries(root: Path, tools) -> list[str]:
    """tools.skills plus skills discovered from tools.plugins (deduped)."""
    out: list[str] = []
    seen: set[str] = set()
    for skill in list(tools.skills) + _plugin_skill_entries(root, tools):
        key = (skill or "").strip()
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(key)
    return out


class Injector:
    def __init__(self, root: Path, workspace: Path | None = None) -> None:
        self.root = root
        self.ws = workspace or (root / layout.WORKSPACE)
        # Preview only: {plan file name: text} shown instead of / in addition to artifacts/plan (no writes).
        self.plan_override: dict[str, str] = {}

    def describe_injection(self, node: Node, agent: str) -> dict:
        """Backward-compatible planned/actual rule snapshot (work-record)."""
        report = self.build_session_injection_report(node, agent, attempt=0, user_prompt="")
        return {
            "planned": report.get("planned") or {},
            "actual": report.get("actual") or {},
            "sections": report.get("sections") or {},
            "ok": report.get("ok"),
        }

    def build_session_injection_report(
        self,
        node: Node,
        agent: str,
        *,
        attempt: int,
        user_prompt: str,
        run_id: str = "",
        rev: int | None = None,
    ) -> dict[str, Any]:
        """Today's口径: three sections (system / tools / user) with ok/fail each.

        Not the 10-10 intended↔effective diff. Host-authored; pi first_request.json is对照 only.
        """
        planned_global: list[str] = []
        loaded: list[str] = []
        rule_failed: list[dict[str, str]] = []
        rule_paths: list[str] = []
        planned_inject = list(node.inject)
        planned_agent = list(node.agents[agent].rules)
        skipped_rules: list[dict[str, str]] = []
        specs_map: dict[str, Spec] = {}
        for prod in node.produces:
            if prod.spec and prod.spec not in specs_map:
                try:
                    specs_map[prod.spec] = load_spec(self.root, prod.spec)
                except Exception:  # noqa: BLE001
                    pass
        rule_bound = agent_bound_spec(self.root, node, agent, specs_map or None)

        try:
            skip_files, trim_map = merged_rules_policy(node, agent)
            for rule in load_global_rules(self.root, node=node, agent=agent, specs=specs_map or None):
                planned_global.append(rule.id)
                if rule_skipped(rule.id, skip_files):
                    skipped_rules.append({"path": rule.id, "error": "rules_skip"})
                    continue
                loaded.append(rule.id)
                rule_paths.append(rule.id)
            for rel in planned_inject + planned_agent:
                try:
                    rule = load_rule(self.root, rel)
                    if not rule.enabled:
                        skipped_rules.append({"path": rel, "error": "disabled_or_not_applicable"})
                        continue
                    if not inject_when_matches(node, agent, rule.inject_when, bound=rule_bound):
                        skipped_rules.append({"path": rel, "error": "inject_when"})
                        continue
                    if rule_skipped(rule.id, skip_files):
                        skipped_rules.append({"path": rel, "error": "rules_skip"})
                        continue
                    loaded.append(rule.id or rel)
                    rule_paths.append(rel)
                except Exception as exc:  # noqa: BLE001
                    rule_failed.append({"path": rel, "error": str(exc)[:300]})
        except Exception as exc:  # noqa: BLE001
            rule_failed.append({"path": "rules/global/*", "error": str(exc)[:300]})

        spec_id = rule_bound.id if rule_bound else ""
        system_text = ""
        system_errors: list[dict[str, str]] = list(rule_failed)
        try:
            active_rules: dict[str, str] = {}
            system_text = self.system(node, agent, specs=specs_map or None, active_rules=active_rules)
            loaded = list(active_rules)
            rule_paths = list(active_rules.values())
        except Exception as exc:  # noqa: BLE001
            system_errors.append({"path": "(system)", "error": str(exc)[:300]})
        system_ok = bool(system_text.strip()) and not system_errors

        tools = node.agents[agent].tools
        from backend.workflow.pi_driver import effective_file_tools, mcp_permission_tools
        file_tools = effective_file_tools(node, agent, root=self.root)
        mcp_tools = mcp_permission_tools(self.root, node, agent)
        # Report tools must match real MCP/permission: submit only for primary or verdict.
        report_file_tools = list(file_tools) + [layout.submit_tool()]
        skill_rows: list[dict[str, Any]] = []
        tool_errors: list[dict[str, str]] = []
        for skill in _effective_skill_entries(self.root, tools):
            rel, label = _skill_prompt_path(skill)
            path = self.root / rel
            exists = path.is_file()
            skill_rows.append({"name": label, "path": rel, "ok": exists})
            if not exists:
                tool_errors.append({"path": rel, "error": "skill_missing"})
        tools_ok = not tool_errors

        user_text = user_prompt or ""
        user_errors: list[dict[str, str]] = []
        segments: list[str] = []
        for name in ("plan", "inputs", "rework", "redo_policy", "redo_reason", "executor_submit"):
            if f"<{name}>" in user_text:
                segments.append(name)
        segments += [f"deliverable_{m}" for m in re.findall(r"<deliverable_([^>]+)>", user_text)]
        if not user_text.strip():
            user_errors.append({"path": "(user_prompt)", "error": "empty_user_prompt"})
        user_ok = bool(user_text.strip()) and not user_errors

        overall = system_ok and tools_ok and user_ok
        sections = {
            "system_prompt": {
                "ok": system_ok,
                "label": "顶层提示词",
                "paths": rule_paths,
                "skipped": skipped_rules,
                "agent_title": (node.agents[agent].definition.title or ""),
                "chars": len(system_text),
                "content": system_text,
                "errors": system_errors,
            },
            "tools": {
                "ok": tools_ok,
                "label": "工具",
                "file_tools": report_file_tools,
                "mcp": list(tools.mcp),
                "plugins": list(getattr(tools, "plugins", []) or []),
                "mcp_tools": mcp_tools,
                "skills": skill_rows,
                "errors": tool_errors,
            },
            "user_prompt": {
                "ok": user_ok,
                "label": "普通提示词",
                "segments": segments,
                "chars": len(user_text),
                "content": user_text,
                "errors": user_errors,
            },
        }
        return {
            "schema": "harness.injection.session/2",
            "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
            "run_id": run_id,
            "node": node.id,
            "run_key": node.run_key,
            "rev": node.rev if rev is None else rev,
            "agent": agent,
            "attempt": attempt,
            "role": rule_bound.form if rule_bound else "workspace",
            "planned": {
                "global_rules": planned_global,
                "inject": planned_inject,
                "agent_rules": planned_agent,
            },
            "actual": {
                "loaded": loaded,
                "failed": rule_failed,
                "system_chars": len(system_text),
                "ok": overall,
                "spec_id": spec_id,
            },
            "sections": sections,
            "ok": overall,
        }

    def _rule_prompt_text(self, node: Node, agent: str, rule, *, skip_files: set[str], trim_map: dict[str, set[str]]) -> str:
        rule_ref = rule.id
        if rule_skipped(rule_ref, skip_files):
            return ""
        trim_ids = rule_trim_ids(rule_ref, trim_map)
        text = assemble_rule_prompt(rule, skip_item_ids=trim_ids).strip()
        if layout.node_uses_run_deliverables(node) and "write_boundary" not in trim_ids:
            ref = (rule_ref or "").replace("\\", "/")
            if ref.endswith("00-redlines.yaml") or ref.endswith("rules/global/00-redlines.yaml"):
                old = (
                    "- 只能写入宿主授予的目录：本节点的 `workspace/runs/<节点>/` "
                    "和本节点交付物对应的 `workspace/artifacts/<类型>/`。越界读写会被宿主拦截并记录。"
                )
                new = f"- {layout.BOM_EXTRACT_WRITE_BOUNDARY_ITEM}"
                if old in text:
                    text = text.replace(old, new)
        return text

    # ---- system prompt: global rules, bound spec, observer usage, node rules, agent and tools ----
    def system(self, node: Node, agent: str, specs: dict[str, Spec] | None = None,
               *, active_rules: dict[str, str] | None = None) -> str:
        parts = []
        skip_files, trim_map = merged_rules_policy(node, agent)
        bound = agent_bound_spec(self.root, node, agent, specs)
        seen: dict[str, str] = {}

        def append_rule(target, rule):
            if not rule.enabled:
                return
            if not inject_when_matches(node, agent, rule.inject_when, bound=bound):
                return
            text = self._rule_prompt_text(node, agent, rule, skip_files=skip_files, trim_map=trim_map)
            if not text:
                return
            block = f"# {rule.title}\n{text}"
            if rule.id in seen:
                if seen[rule.id] != block:
                    raise ConfigError(f"conflicting rule text for {rule.id}")
                return
            seen[rule.id] = block
            target.append(block)
            if active_rules is not None:
                active_rules[rule.id] = rule._source_path or rule.id

        def append_usage(target, spec, audience, variables):
            if spec.usage_template:
                rules = parse_usage_rules(spec.usage_template, spec_id=spec.id,
                                          source=spec.path, variables=variables)
                for rule in rules:
                    if rule.audience in (audience, "all"):
                        append_rule(target, rule)

        for rule in load_global_rules(self.root, node=node, agent=agent, specs=specs):
            append_rule(parts, rule)
        if bound and bound.format == "package" and bound.prompt_status != "deferred":
            variables = package_template_vars(node)
            body = render_package_text(bound.prompt_template, bound.path, variables).strip()
            blocks = [body] if body else []
            append_usage(blocks, bound, "bound", variables)
            for rel in bound.shared_rules:
                if (self.root / "harness" / rel).is_file():
                    append_rule(blocks, load_rule(self.root, rel))
            if blocks:
                content = "\n\n".join(blocks)
                parts.append(f"<spec id={bound.id} version={bound.version} form={bound.form}>\n{content}\n</spec>")
        for ref in dict.fromkeys(prod.spec for prod in node.produces if prod.spec):
            produced = (specs or {}).get(ref) or load_spec(self.root, ref)
            if produced.format == "package" and produced.prompt_status != "deferred" and (
                bound is None or produced.id != bound.id
            ):
                append_usage(parts, produced, "observer", package_template_vars(node))
        for extra in node.inject + node.agents[agent].rules:
            append_rule(parts, load_rule(self.root, extra))
        agent_def = node.agents[agent].definition
        parts.append(f"# {agent_def.title}\n{agent_def.prompt.strip()}" if agent_def.title else agent_def.prompt.strip())
        tools = node.agents[agent].tools
        is_review_target = bool(bound and (bound.on_enter or {}).get("review_target"))
        can_write = node.is_writer(agent)
        finish = f"完成时调用 {layout.submit_tool()}。"
        tool_bits = "read、ls、grep、find"
        if can_write:
            tool_bits += "、write、edit"
        elif is_review_target:
            tool_bits += "、write"  # notes only; scope-limited
        lines = ["# 工具与技能",
                 f"- 文件工具：{tool_bits}；{finish}"]
        mcp_names = list(tools.mcp)
        if getattr(tools, "plugins", None):
            from harness.tools.claude_plugin import resolve_plugins

            for plugin in resolve_plugins(self.root, list(tools.plugins)):
                for server in plugin.mcp_servers:
                    if server.name not in mcp_names:
                        mcp_names.append(server.name)
            lines.append("- plugins：" + "、".join(tools.plugins))
        if mcp_names:
            lines.append("- MCP：" + "、".join(mcp_names))
        # Explicit allow-lists are part of the model-facing tool list. Verdict
        # readonly fallback stays in the permission policy only, so roles without
        # mcp_allow (including T1) keep their previous system-prompt line.
        if any(tools.mcp_allow.get(name) for name in mcp_names):
            from backend.workflow.pi_driver import mcp_permission_tools

            listed = mcp_permission_tools(self.root, node, agent)
            if listed:
                lines.append("- MCP 工具：" + "、".join(listed))
        for skill in _effective_skill_entries(self.root, tools):
            rel, label = _skill_prompt_path(skill)
            lines.append(f"- 技能 {label}：`{rel}`（需要时自己读取）")
        parts.append("\n".join(lines))
        return "\n\n".join(parts) + "\n"

    # ---- user message (5, 6, 7) ----
    def __call__(self, node: Node, agent: str, attempt: int, rework: str | None, specs: dict[str, Spec],
                 context: dict | None = None) -> str:
        ctx = context or {}
        art = self.ws / "artifacts"
        out = []
        plan_dir = art / "plan"
        plans: list[Path] = []
        if plan_dir.is_dir():
            seen: set[str] = set()
            for pattern in ("*.yaml", "*.yml", "*.md"):
                for path in plan_dir.glob(pattern):
                    if path.name in seen:
                        continue
                    seen.add(path.name)
                    plans.append(path)
            plans.sort(key=lambda path: path.name)
        texts = {p.name: p.read_text(encoding="utf-8") for p in plans}
        texts.update(self.plan_override)
        ui = node.user_inject
        omit = set(ui.omit_sections)
        if "plan" not in omit:
            out.append(_section("plan", "\n\n".join(texts[k] for k in sorted(texts)) or "（无计划）"))
        if "inputs" not in omit:
            inputs = []
            for req in node.requires:
                target = art / req
                kind = "目录" if target.is_dir() else "文件"
                count = f"，{sum(1 for p in target.rglob('*') if p.is_file())} 个文件" if target.is_dir() else ""
                note = "，最新版本" if ".rev" in req else ""
                inputs.append(f"- `{target}`（{kind}{count}{note}，上游产物，只读）")
            if node.id in KNOWLEDGE_INPUT_NODES and agent in KNOWLEDGE_INPUT_AGENTS:
                inputs.append(render_knowledge_inputs(self.root))
            out.append(_section("inputs", "\n".join(inputs) or "（本节点没有上游产物）"))
        previous_blocked = render_previous_blocked(self.root, node, agent, attempt, ctx)
        if previous_blocked:
            out.append(previous_blocked)
        checklist_path = layout.node_checklist_path(self.ws, node.run_key)
        run_deliverables = layout.node_uses_run_deliverables(node)
        runs = layout.node_dir(self.ws, node.run_key)
        fb_dir = layout.node_feedback_dir(self.ws, node.run_key, node.id)
        grouped: dict[str, list] = {}
        spec_by_id: dict[str, Spec] = {}
        for prod in node.produces:
            spec = specs[prod.spec]
            grouped.setdefault(spec.id, []).append(prod)
            spec_by_id[spec.id] = spec
        bound = agent_bound_spec(self.root, node, agent, specs)
        is_review_target = bool(bound and (bound.on_enter or {}).get("review_target"))
        pkg_vars = package_template_vars(node)
        rev_note = ""
        if node.rev:
            n = node.rev
            rev_note = (
                f"本次是第 {n} 版（rev {n}）：原文件和更早版本保持不动（只读）。本节点在产出目录写的每个文件/目录都在扩展名前加 "
                f"`.rev{n}`（如 `bom.rev{n}.md`、`LCI.rev{n}/`、`results.rev{n}.json`、`raw.rev{n}/`），"
                f"规格里写的无后缀文件名都按此改名；文件内互相引用的路径也用改名后的。"
            )
        for spec_id in sorted(grouped):
            prods = grouped[spec_id]
            spec = spec_by_id[spec_id]
            prod = prods[0]
            path_line = f"交付路径：`{layout.produce_target(self.ws, node, prod.path)}`"
            if spec.format == "package" and bound is not None and spec.id == bound.id:
                body = [path_line]
                if rev_note:
                    body.insert(1, rev_note)
                body.append("交付说明见系统提示词中的 `<spec id=…>`。")
            elif spec.format == "package":
                body = [path_line]
                if rev_note:
                    body.insert(1, rev_note)
                ref = render_package_text(spec.prompt_template, spec.path, pkg_vars).strip()
                if ref:
                    body.append(ref)
            else:
                body = [path_line, spec.prompt.strip()]
                if rev_note:
                    body.insert(1, rev_note)
            summary = schema_summary(spec.schema_)
            if summary:
                spec_rel = spec.path or resolve_spec_path(self.root, prod.spec).relative_to(self.root).as_posix()
                body.append(f"结构摘要（完整 schema：`{spec_rel}` 的 schema）：\n{summary}")
            if is_review_target:
                body.insert(0, "审核对象：")
            out.append(_section(f"deliverable_{spec_id}", "\n\n".join(body)))
        can_terminate = not is_review_target and any(e.to in TERMINALS for e in node.outgoing(agent))
        policy = redo_policy(node, specs, ctx.get("redo_targets") or {}, can_terminate)
        if policy and "redo_policy" not in omit:
            out.append(_section("redo_policy", policy))
        if ctx.get("redo"):
            out.append(_section("redo_reason", redo_reason_text(ctx["redo"])))
        last = ctx.get("executor_last")
        route_state = render_route_state(agent, ctx)
        if route_state:
            out.append(route_state)
        if is_review_target:
            if last:
                out.append(_section("executor_submit", json.dumps(last, ensure_ascii=False, indent=2)))
            if run_deliverables:
                notes = layout.run_agent_notes_path(self.ws, node.run_key, agent)
                work_dir = layout.run_agent_work_dir(self.ws, node.run_key, agent)
                out.append(
                    f"审核笔记可写到 `{notes}`（必须是该文件 path；`{work_dir}` 是中间目录，禁止用 write 覆盖成文件）。"
                )
            else:
                notes = runs / agent / "notes.md"
                out.append(
                    f"审核笔记可写到 `{notes}`（必须是该文件路径；`{runs / agent}` 是节点目录，禁止用 write 覆盖成文件）。"
                )
        else:
            if run_deliverables:
                inter = layout.run_agent_work_dir(self.ws, node.run_key, agent)
                out.append(f"中间文件写到 `{inter}`。")
            else:
                out.append(f"中间文件写到 `{runs}`。")
            if node.is_writer(agent) and node_uses_run_checklist(self.root, node):
                out.append(
                    f"题面短清单（checklist）写到 `{checklist_path}`，"
                    f'形状 {{"items":["对象×所问指标", ...]}}（只依题面，读文前写入）。'
                )
        fb_rounds = sorted(
            int(p.stem.split("_")[1]) for p in fb_dir.glob("round_*.md") if p.stem.startswith("round_")
        )
        if fb_rounds:
            fb_lines = "\n".join(f"- `{fb_dir / f'round_{r}.md'}`" for r in fb_rounds)
            fb_body = f"目录 `{fb_dir}`（只读）：\n{fb_lines}"
        else:
            fb_body = f"目录 `{fb_dir}`（只读；尚无 round_*.md）。"
        out.append(_section("host_feedback", fb_body))
        blocks = [b for b in ctx.get("host_blocks") or [] if isinstance(b, dict)
                  and b.get("node_run_key") == node.run_key and b.get("status") == "open"]
        if is_review_target and attempt > 1:
            if "host_blocks" in ctx:
                prior = next((b for b in reversed(blocks) if b.get("kind") == "rework"), None)
                rework = read_feedback(self.ws / prior["payload_ref"]) if prior and prior.get("payload_ref") else None
            # Cursor B: re-review must newly submit; prior reject issues optional.
            # T2/T3 04 form a new independent ruling before re-reading the deliverable.
            # Other nodes, including T1, keep the previous wording.
            if node.id in ("lci-triage-04", "lci-mapping-04"):
                parts = [
                    "执行者已按上轮 issues 改过产物。复审必须重新独立裁定，不得因为已经 reject 过而降低标准。",
                    "先读 `<plan>`，独立检索并在审核笔记写下独立裁定，然后再读当前交付物比对。",
                    f"**本回合必须再次调用 {layout.submit_tool()} 提交新的 verdict**；"
                    "上轮已接受的 verdict 不算本回合交付。",
                ]
            else:
                parts = [
                    "执行者已按上轮 issues 改过产物；请重读当前交付文件，"
                    f"**本回合必须再次调用 {layout.submit_tool()} 提交新的 verdict**；"
                    "上轮已接受的 verdict 不算本回合交付。"
                ]
            if rework:
                parts.append("上轮 reject 要点：\n" + rework.strip())
            out.append(_section("re_review", "\n\n".join(parts)))
        elif not is_review_target and "host_blocks" not in ctx and rework and attempt > 1:
            out.append(_section("rework", "只改下面这些问题，其他保持不变。\n\n" + rework))
        digest_by_snap = {
            str(row.get("snapshot_path") or "").replace("\\", "/"): str(row.get("sha256") or "")
            for row in (ctx.get("results") or [])
            if isinstance(row, dict)
        }
        for blk in blocks:
            if blk.get("target_agent") != agent:
                continue
            kind = blk.get("kind")
            ref = (blk.get("payload_ref") or "").strip()
            body = ""
            if ref:
                p = Path(ref)
                if not p.is_absolute():
                    p = self.ws / ref
                if p.is_file():
                    import hashlib

                    raw = p.read_bytes()
                    ref_norm = ref.replace("\\", "/")
                    expect = str(blk.get("snapshot_sha256") or "") or digest_by_snap.get(ref_norm, "")
                    if kind == "result" and expect:
                        if hashlib.sha256(raw).hexdigest() != expect:
                            raise ValueError(f"result 快照与登记摘要不一致：{ref}")
                    body = raw.decode("utf-8", errors="replace")
            if kind == "rework" and not is_review_target and body.strip():
                out.append(_section("rework", "只改下面这些问题，其他保持不变。\n\n" + read_feedback(p).strip()))
            if kind == "check_failure" and body:
                body = read_feedback(p)
            if kind in ("task", "handoff", "review_result", "check_failure", "result") and body.strip():
                out.append(_section(kind, body))
        return "\n\n".join(out) + "\n"


SESSION_INJECTION_SCHEMA = "harness.injection.session/2"


def session_snapshot_dir(
    root: Path, run_id: str, node_id: str, agent: str, attempt: int, *, rev: int = 0
) -> Path:
    """Match pi-runtime sessionSnapshotDir: .local/runs/<run>/sessions/<node>[@rev].<agent>.<attempt>/"""

    def safe(s: str) -> str:
        return "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in (s or "x"))

    node_part = f"{node_id}@rev{rev}" if rev else node_id
    return (
        root
        / ".local"
        / "runs"
        / safe(run_id or "adhoc")
        / "sessions"
        / f"{safe(node_part)}.{safe(agent)}.{int(attempt) or 0}"
    )


def render_session_injection_md(report: dict[str, Any]) -> str:
    """Human-readable per-session injection doc (today's three-section口径)."""
    sections = report.get("sections") or {}
    lines = [
        "# 会话注入文档 / Session injection",
        "",
        f"- schema: `{report.get('schema')}`",
        f"- run_id: `{report.get('run_id') or '—'}`",
        f"- node: `{report.get('node')}` run_key=`{report.get('run_key')}` rev={report.get('rev')}",
        f"- agent: `{report.get('agent')}` role=`{report.get('role')}` attempt={report.get('attempt')}",
        f"- overall: **{'OK' if report.get('ok') else 'FAIL'}**",
        "",
        "> 对齐 docs/architecture/DESIGN.md：顶层规则 → 工具技能 → 任务上下文用户消息。",
        "> 非 10-10 intended↔effective；pi-runtime `injection/first_request.json` 仅作对照。",
        "",
    ]
    for key in ("system_prompt", "tools", "user_prompt"):
        sec = sections.get(key) or {}
        mark = "成功" if sec.get("ok") else "失败"
        lines.append(f"## {sec.get('label') or key}（注入{mark}）")
        lines.append("")
        if key == "system_prompt":
            paths = sec.get("paths") or []
            lines.append(f"- 路径/规则：{', '.join(f'`{p}`' for p in paths) or '（无）'}")
            if sec.get("agent_title"):
                lines.append(f"- agent prompt：{sec['agent_title']}")
            lines.append(f"- 字符数：{sec.get('chars', 0)}")
            for err in sec.get("errors") or []:
                lines.append(f"- ERROR `{err.get('path')}`: {err.get('error')}")
            lines.append("")
            lines.append("### 内容")
            lines.append("")
            lines.append("```text")
            lines.append((sec.get("content") or "").rstrip() or "（空）")
            lines.append("```")
        elif key == "tools":
            lines.append(f"- 文件工具：{', '.join(sec.get('file_tools') or []) or '（无）'}")
            lines.append(f"- MCP：{', '.join(sec.get('mcp') or []) or '（无）'}")
            if sec.get("mcp_tools"):
                lines.append(f"- MCP 工具：{', '.join(sec.get('mcp_tools') or [])}")
            skills = sec.get("skills") or []
            if not skills:
                lines.append("- 技能：（无）")
            else:
                for sk in skills:
                    st = "OK" if sk.get("ok") else "MISSING"
                    lines.append(f"- 技能 [{st}] `{sk.get('name')}` → `{sk.get('path')}`")
            for err in sec.get("errors") or []:
                lines.append(f"- ERROR `{err.get('path')}`: {err.get('error')}")
        else:
            segs = sec.get("segments") or []
            lines.append(f"- 分段：{', '.join(segs) or '（未解析到标签）'}")
            lines.append(f"- 字符数：{sec.get('chars', 0)}")
            for err in sec.get("errors") or []:
                lines.append(f"- ERROR `{err.get('path')}`: {err.get('error')}")
            lines.append("")
            lines.append("### 内容")
            lines.append("")
            lines.append("```text")
            lines.append((sec.get("content") or "").rstrip() or "（空）")
            lines.append("```")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _session_leaf_name(node_id: str, agent: str, attempt: int, *, rev: int = 0) -> str:
    def safe(s: str) -> str:
        return "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in (s or "x"))

    node_part = f"{node_id}@rev{rev}" if rev else node_id
    return f"{safe(node_part)}.{safe(agent)}.{int(attempt) or 0}"


def workspace_session_injection_dir(
    workspace: Path, node_id: str, agent: str, attempt: int, *, rev: int = 0
) -> Path:
    """Live workspace mirror: workspace/runs/_run/sessions/<node>.<agent>.<attempt>/"""
    return workspace / "runs" / "_run" / "sessions" / _session_leaf_name(
        node_id, agent, attempt, rev=rev
    )


def audit_session_injection_dir(
    workspace: Path, run_id: str, node_id: str, agent: str, attempt: int, *, rev: int = 0
) -> Path:
    """Durable per-run copy (survives prepare_fresh): workspace/audit/runs/<run_id>/sessions/..."""
    def safe(s: str) -> str:
        return "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in (s or "x"))

    return (
        workspace
        / "audit"
        / "runs"
        / safe(run_id or "adhoc")
        / "sessions"
        / _session_leaf_name(node_id, agent, attempt, rev=rev)
    )


def _write_injection_pair(dest: Path, report: dict[str, Any]) -> Path:
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "injection.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (dest / "injection.md").write_text(render_session_injection_md(report), encoding="utf-8")
    return dest


def write_session_injection_doc(
    root: Path,
    report: dict[str, Any],
    *,
    workspace: Path | None = None,
) -> Path:
    """Write injection.md + injection.json.

    Always writes under ``.local/runs/<run>/sessions/...`` (serve-side snapshot).
    When ``workspace`` is set, also writes:
    - ``workspace/runs/_run/sessions/...`` (live, wiped by next prepare_fresh)
    - ``workspace/audit/runs/<run_id>/sessions/...`` (durable across cases)

    Returns the workspace ``_run`` dest when available, else the audit dest, else ``.local``.
    """
    run_id = str(report.get("run_id") or "adhoc")
    node_id = str(report.get("node") or "node")
    agent = str(report.get("agent") or "agent")
    attempt = int(report.get("attempt") or 0)
    rev = int(report.get("rev") or 0)

    local_dest = session_snapshot_dir(root, run_id, node_id, agent, attempt, rev=rev)
    _write_injection_pair(local_dest, report)

    primary = local_dest
    if workspace is not None:
        ws_dest = workspace_session_injection_dir(workspace, node_id, agent, attempt, rev=rev)
        _write_injection_pair(ws_dest, report)
        audit_dest = audit_session_injection_dir(
            workspace, run_id, node_id, agent, attempt, rev=rev
        )
        _write_injection_pair(audit_dest, report)
        primary = ws_dest
    return primary


def injection_event_payload(report: dict[str, Any], *, session_doc: str = "") -> dict[str, Any]:
    """Compact structured fields for events.jsonl ``injection``."""
    sections = report.get("sections") or {}
    compact: dict[str, Any] = {}
    for key, sec in sections.items():
        if not isinstance(sec, dict):
            continue
        row: dict[str, Any] = {
            "ok": sec.get("ok"),
            "label": sec.get("label"),
            "errors": sec.get("errors") or [],
        }
        if key == "system_prompt":
            row.update({"paths": sec.get("paths") or [], "chars": sec.get("chars", 0)})
        elif key == "tools":
            row.update(
                {
                    "file_tools": sec.get("file_tools") or [],
                    "mcp": sec.get("mcp") or [],
                    "mcp_tools": sec.get("mcp_tools") or [],
                    "skills": sec.get("skills") or [],
                }
            )
        else:
            row.update({"segments": sec.get("segments") or [], "chars": sec.get("chars", 0)})
        compact[key] = row
    return {
        "schema": report.get("schema"),
        "ok": report.get("ok"),
        "planned": report.get("planned") or {},
        "actual": report.get("actual") or {},
        "sections": compact,
        "session_doc": session_doc,
    }
