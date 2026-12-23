"""Session injection (harness-arch-v6 §4.3, §5.3).

System prompt: global rules -> the message spec's role prompt (``harness/specs/message/prompts/
{orchestrator,subagent,reviewer}.md``; reviewer = subagent + reviewer) -> ``<spec id=…>`` (product spec prompt +
shared rules, for every agent of the node) -> node ``inject`` rules -> the agent file's ``prompt`` -> tools list.
User message: ``<plan>`` + ``<inputs>`` -> ``<deliverable_<spec>>`` (paths, rev note, schema summary; every
agent) -> ``<redo_policy>`` (from ``node.yaml redo``) / ``<redo_reason>`` -> ``<check_failure>`` (orchestrator
after a rejected ``deliver exit=submit``) -> ``<message from=… intent=…>`` (only the message just routed to
this agent). No ``<route_state>``: the orchestrator calls ``node_status`` itself (t265u).
"""
from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from backend.workflow import layout
from backend.workflow.config import (
    ConfigError,
    Node,
    Spec,
    assemble_rule_prompt,
    inject_when_matches,
    load_global_rules,
    load_rule,
    load_spec,
    merged_rules_policy,
    package_template_vars,
    render,
    render_package_text,
    rule_skipped,
    rule_trim_ids,
    template_vars,
)

MAX_SCHEMA_SUMMARY = 4000


def read_feedback(path: Path) -> str:
    text = path.read_text(encoding="utf-8")
    return re.sub(r"^<!-- source: [^\n]* -->\n", "", text, count=1)



def _schema_hint(root: Path, spec: Spec) -> str:
    """Show every schema-bearing slot and its run-local template within one prompt budget."""
    from harness.tools.shared.spec_runtime.product import output_schema

    slots = [s for s, meta in spec.outputs.items() if meta.get("schema")]
    blocks = []
    for slot in slots:
        shown = f"workspace/input/specs/{spec.id}/{spec.outputs[slot]['schema']}"
        summary = schema_summary(output_schema(root, spec, slot))
        limit = MAX_SCHEMA_SUMMARY // len(slots)
        if len(summary) > limit:
            summary = summary[:limit].rsplit("\n", 1)[0] + "\n…"
        blocks.append(f"{slot} 结构摘要（完整 schema：`{shown}`）\n{summary}")
    return "\n\n".join(blocks)


def _section(name: str, body: str) -> str:
    return f"<{name}>\n{body.strip()}\n</{name}>"


def schema_summary(schema: dict | None) -> str:
    if not schema:
        return ""

    def walk(node: dict, path: str, out: list[str], depth: int) -> None:
        if depth > 6 or not isinstance(node, dict):
            return
        typ = node.get("type") or node.get("$ref") or "any"
        if "enum" in node:
            typ = " | ".join(json.dumps(v, ensure_ascii=False) for v in node["enum"])
        if "const" in node:
            typ = json.dumps(node["const"], ensure_ascii=False)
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
    return "\n".join(lines)


REDO_RULE_ORCHESTRATOR = ("凡是本节点能修正的问题，不得 deliver blocked，也不得 redo_upstream；"
                          "只有满足上面判据时才用 deliver exit=redo_upstream，并给出证据。")
REDO_RULE_SUBAGENT = "发现疑似上游问题时，用 send（intent: report 或 blocked）把证据报告给编排者，由编排者决定是否回溯。"


def redo_policy(node: Node, targets: dict[str, list[str]], orchestrator: bool) -> str:
    """<redo_policy> from ``node.yaml redo`` (§6.1)."""
    if not targets:
        return "本节点不能请求回溯上游（没有可回溯的上游节点）。问题都在本节点内解决。"
    lines = ["可回溯的上游节点及其交付物：" + "；".join(f"{n}（{', '.join(p)}）" for n, p in targets.items())]
    if node.redo.criteria:
        lines.append("允许回溯的判据：\n" + "\n".join(f"- {c}" for c in node.redo.criteria))
    else:
        lines.append("允许回溯的判据：上游交付物有错误或缺失，且本节点无法从资料自行确定。")
    if node.redo.not_upstream:
        lines.append("不属于回溯的情况（本节点自行处理）：\n" + "\n".join(f"- {c}" for c in node.redo.not_upstream))
    lines.append(REDO_RULE_ORCHESTRATOR if orchestrator else REDO_RULE_SUBAGENT)
    return "\n\n".join(lines)


def redo_reason_text(redo: dict) -> str:
    return (f"本节点因下游 {redo.get('requested_by')} 的回溯请求而重做。\n"
            f"- 交付物：{redo.get('artifact')}；字段：{redo.get('field')}\n- 证据：{redo.get('evidence')}\n"
            f"- 要求的修改：{redo.get('requested_change')}\n上一版产物保留在原位置（只读），本次写新版本。")


def render_message(msg: dict) -> str:
    """``<message from=… intent=…>``: body + file list + verdict (§5.3)."""
    parts = [msg.get("body") or ""]
    files = msg.get("files") or []
    if files:
        rows = []
        for f in files:
            note = f"；{f['note']}" if f.get("note") else ""
            mode = "可读写" if f.get("mode") == "rw" else "只读"
            rows.append(f"- `{f['path']}`（{mode}{note}）")
        parts.append("文件：\n" + "\n".join(rows))
    if msg.get("verdict"):
        parts.append("verdict：\n" + json.dumps(msg["verdict"], ensure_ascii=False, indent=2))
    if msg.get("reason"):
        parts.append("reason：" + str(msg["reason"]))
    body = "\n\n".join(p for p in parts if p.strip())
    return f"<message from={msg.get('from')} intent={msg.get('intent')} seq={msg.get('seq')}>\n{body.strip()}\n</message>"


def role_prompt_keys(node: Node, agent: str) -> list[str]:
    kind = node.kind(agent)
    if kind == "orchestrator":
        return ["orchestrator"]
    return ["subagent", "reviewer"] if kind == "reviewer" else ["subagent"]


def _tool_package_skills(root: Path, tools: list[str], workspace: Path | None = None) -> list[str]:
    """Skill paths shown to the agent: prefer ``workspace/input/tools/...`` copies (D23 K5)."""
    if not tools:
        return []
    from harness.tools._adapter import resolve_plugins

    out: list[str] = []
    ws = workspace
    for plugin in resolve_plugins(root, list(tools)):
        for rel in plugin.skill_paths:
            if rel in out:
                continue
            if ws is not None:
                # plugin.skill_paths are repo-relative like harness/tools/<id>/skills/...
                marker = "harness/tools/"
                if rel.startswith(marker):
                    copy_rel = "workspace/input/tools/" + rel[len(marker):]
                    if (root / copy_rel).is_file() or (ws / "input" / "tools" / rel[len(marker):]).is_file():
                        out.append(copy_rel)
                        continue
            out.append(rel)
    return out


class Injector:
    def __init__(self, root: Path, workspace: Path | None = None) -> None:
        self.root = root
        self.ws = workspace or (root / layout.WORKSPACE)
        # Preview only: {plan file name: text} shown instead of / in addition to input/plan (no writes).
        self.plan_override: dict[str, str] = {}

    def describe_injection(self, node: Node, agent: str) -> dict:
        report = self.build_session_injection_report(node, agent, attempt=0, user_prompt="")
        return {k: report.get(k) or {} for k in ("planned", "actual", "sections")} | {"ok": report.get("ok")}

    # ---- system prompt ----
    def system(self, node: Node, agent: str, specs: dict[str, Spec] | None = None,
               *, active_rules: dict[str, str] | None = None) -> str:
        from harness.tools.shared.spec_runtime.package import load_message_package

        parts: list[str] = []
        skip_files, trim_map = merged_rules_policy(node, agent)
        seen: dict[str, str] = {}

        def append_rule(target: list[str], rule) -> None:
            if not rule.enabled or not inject_when_matches(node, agent, rule.inject_when):
                return
            if rule_skipped(rule.id, skip_files):
                return
            text = assemble_rule_prompt(rule, skip_item_ids=rule_trim_ids(rule.id, trim_map)).strip()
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

        for rule in load_global_rules(self.root, node=node, agent=agent):
            append_rule(parts, rule)
        message = load_message_package(self.root)
        variables = {**template_vars(), "for_spec": node.produces.spec}
        msg_blocks = [render_package_text(message.prompt_template, message.path, variables).strip()]
        for key in role_prompt_keys(node, agent):
            msg_blocks.append(render_package_text(message.prompts[key], f"{message.path}/prompts/{key}.md",
                                                  variables).strip())
        parts.append(f"<spec id={message.id} version={message.version} kind=message>\n"
                     + "\n\n".join(b for b in msg_blocks if b) + "\n</spec>")
        spec = (specs or {}).get(node.produces.spec) or load_spec(self.root, node.produces.spec)
        pkg_vars = package_template_vars(node)
        blocks = [render_package_text(spec.prompt_template, spec.path, pkg_vars).strip()]
        for rel in spec.shared_rules:
            if (self.root / "harness" / rel).is_file():
                append_rule(blocks, load_rule(self.root, rel))
        content = "\n\n".join(b for b in blocks if b)
        if content:
            parts.append(f"<spec id={spec.id} version={spec.version} kind=product>\n{content}\n</spec>")
        for extra in node.inject:
            append_rule(parts, load_rule(self.root, extra))
        cfg = node.agent(agent)
        if cfg.prompt.strip():
            parts.append(render(cfg.prompt.strip(), f"{node.workflow}/{node.id}/agents/{agent}.yaml"))
        parts.append(self._tools_text(node, agent))
        return "\n\n".join(parts) + "\n"

    def _tools_text(self, node: Node, agent: str) -> str:
        from backend.workflow.access import system_tools
        from backend.workflow.pi_driver import (
            effective_file_tools,
            mcp_permission_tools,
        )

        cfg = node.agent(agent)
        lines = ["# 工具与技能", "- 文件工具：" + "、".join(effective_file_tools(node, agent, root=self.root)),
                 "- 系统工具（harness_control）：" + "、".join(system_tools(self.root, node, agent))]
        if cfg.tools and cfg.kind != "orchestrator":
            lines.append("- 工具包：" + "、".join(cfg.tools))
            listed = mcp_permission_tools(self.root, node, agent)
            if cfg.allow and listed:
                lines.append("- MCP 工具：" + "、".join(listed))
            for rel in _tool_package_skills(self.root, cfg.tools, workspace=self.ws):
                lines.append(f"- 技能 {Path(rel).parent.name}：`{rel}`（需要时自己读取）")
        return "\n".join(lines)

    # ---- user message ----
    def __call__(self, node: Node, agent: str, attempt: int, rework: str | None, specs: dict[str, Spec],
                 context: dict | None = None) -> str:
        ctx = context or {}
        art = self.ws / "artifacts"
        out: list[str] = []
        plan_dir = self.ws / "input" / "plan"
        texts: dict[str, str] = {}
        if not self.plan_override and plan_dir.is_dir():
            for pattern in ("*.yaml", "*.yml", "*.md"):
                for path in sorted(plan_dir.glob(pattern)):
                    texts.setdefault(path.name, path.read_text(encoding="utf-8"))
        texts.update(self.plan_override)
        omit = set(node.user_inject.omit_sections)
        if "plan" not in omit:
            out.append(_section("plan", "\n\n".join(texts[k] for k in sorted(texts)) or "（无计划）"))
        if "inputs" not in omit:
            inputs = []
            for req in node.requires:
                target = layout.resolve_require(self.ws, req)
                kind = "目录" if target.is_dir() else "文件"
                count = f"，{sum(1 for p in target.rglob('*') if p.is_file())} 个文件" if target.is_dir() else ""
                note = "，最新版本" if ".rev" in req else ""
                label = "上一轮产物" if req.startswith("previous/") else ("计划" if req.startswith("plan/") else "上游产物")
                inputs.append(f"- `{target}`（{kind}{count}{note}，{label}，只读）")
            out.append(_section("inputs", "\n".join(inputs) or "（本节点没有上游产物）"))
        spec = (specs or {}).get(node.produces.spec) or load_spec(self.root, node.produces.spec)
        body = []
        for slot, rel in node.produces.slots.items():
            mine = slot in node.agent(agent).writes and node.is_writer(agent)
            body.append(f"- {slot}：`{art / rel}`" + ("（你负责写）" if mine else ""))
        body = ["交付路径：\n" + "\n".join(body)]
        if node.rev:
            n = node.rev
            body.append(f"本次是第 {n} 版（rev {n}）：原文件和更早版本保持不动（只读）。上面的路径已是 rev {n} 路径，"
                        f"规格里写的无后缀文件名都按此改名；文件内互相引用的路径也用改名后的。")
        body.append("交付说明见系统提示词中的 `<spec id=" + spec.id + ">`。")
        if summary := _schema_hint(self.root, spec):
            body.append(summary)
        if node.kind(agent) == "reviewer":
            body.insert(0, "审核对象：")
        out.append(_section(f"deliverable_{spec.id}", "\n\n".join(body)))
        own = layout.agent_dir(self.ws, node.run_path, agent)
        if node.is_writer(agent):
            out.append(f"你的工作目录（只有你能读写，中间文件写这里）：`{own}`。")
        if "redo_policy" not in omit:
            out.append(_section("redo_policy", redo_policy(node, ctx.get("redo_targets") or {},
                                                           node.kind(agent) == "orchestrator")))
        if ctx.get("redo"):
            out.append(_section("redo_reason", redo_reason_text(ctx["redo"])))
        if ctx.get("check_failure"):
            out.append(_section("check_failure", ctx["check_failure"]))
        if ctx.get("message"):
            out.append(render_message(ctx["message"]))
        elif node.kind(agent) == "orchestrator" and attempt == 1:
            out.append(_section("node_start", "本节点开始。按 `<deliverable_*>` 拆活，用 send 派给子 agent；"
                                              "需要了解派工情况与剩余预算时调用 node_status。"))
        from harness.tools.shared.lca_report import programmatic_report

        if programmatic_report(spec.id, agent=agent):
            out.append(_section(
                "report_mode",
                "当前已启用程序预组装模式（LCA_REPORT_MODE=programmatic）。调用 spec_scaffold(slot=\"report_json\") "
                "从已审结果生成报告草稿。上游只读，须核实计划、参考流、分析、质量评价与出处。"
                "修订草稿后调用 spec_render(slot=\"report_md\") 和 spec_validate。",
            ))
        return "\n\n".join(out) + "\n"

    # ---- injection report ----
    def build_session_injection_report(self, node: Node, agent: str, *, attempt: int, user_prompt: str,
                                       run_id: str = "", rev: int | None = None) -> dict[str, Any]:
        planned_global: list[str] = []
        rule_failed: list[dict[str, str]] = []
        try:
            planned_global = [r.id for r in load_global_rules(self.root, node=node, agent=agent)]
        except Exception as exc:  # noqa: BLE001
            rule_failed.append({"path": "rules/global/*", "error": str(exc)[:300]})
        system_text, loaded, rule_paths = "", [], []
        system_errors = list(rule_failed)
        try:
            active: dict[str, str] = {}
            system_text = self.system(node, agent, active_rules=active)
            loaded, rule_paths = list(active), list(active.values())
        except Exception as exc:  # noqa: BLE001
            system_errors.append({"path": "(system)", "error": str(exc)[:300]})
        system_ok = bool(system_text.strip()) and not system_errors
        from backend.workflow.access import system_tools
        from backend.workflow.pi_driver import (
            effective_file_tools,
            mcp_permission_tools,
        )

        cfg = node.agent(agent)
        skill_rows, tool_errors = [], []
        for rel in _tool_package_skills(self.root, cfg.tools if cfg.kind != "orchestrator" else []):
            ok = (self.root / rel).is_file()
            skill_rows.append({"name": Path(rel).parent.name, "path": rel, "ok": ok})
            if not ok:
                tool_errors.append({"path": rel, "error": "skill_missing"})
        user_text = user_prompt or ""
        segments = [n for n in ("plan", "inputs", "redo_policy", "redo_reason", "check_failure", "node_start")
                    if f"<{n}>" in user_text]
        segments += [f"deliverable_{m}" for m in re.findall(r"<deliverable_([^>]+)>", user_text)]
        segments += [f"message:{m}" for m in re.findall(r"<message from=\S+ intent=(\S+)", user_text)]
        user_errors = [] if user_text.strip() else [{"path": "(user_prompt)", "error": "empty_user_prompt"}]
        user_ok = not user_errors
        overall = system_ok and not tool_errors and user_ok
        sections = {
            "system_prompt": {"ok": system_ok, "label": "顶层提示词", "paths": rule_paths, "skipped": [],
                              "agent_title": f"{agent}（{cfg.kind}）", "chars": len(system_text),
                              "content": system_text, "errors": system_errors},
            "tools": {"ok": not tool_errors, "label": "工具",
                      "file_tools": effective_file_tools(node, agent, root=self.root),
                      "plugins": list(cfg.tools) if cfg.kind != "orchestrator" else [],
                      "mcp": [layout.CONTROL_SERVER],
                      "mcp_tools": [layout.control_tool(t) for t in system_tools(self.root, node, agent)]
                      + mcp_permission_tools(self.root, node, agent),
                      "skills": skill_rows, "errors": tool_errors},
            "user_prompt": {"ok": user_ok, "label": "普通提示词", "segments": segments, "chars": len(user_text),
                            "content": user_text, "errors": user_errors},
        }
        return {
            "schema": SESSION_INJECTION_SCHEMA,
            "created_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
            "run_id": run_id, "workflow": node.workflow, "node": node.id, "run_key": node.run_key,
            "rev": node.rev if rev is None else rev, "agent": agent, "attempt": attempt, "role": cfg.kind,
            "planned": {"global_rules": planned_global, "inject": list(node.inject), "agent_rules": []},
            "actual": {"loaded": loaded, "failed": rule_failed, "system_chars": len(system_text), "ok": overall,
                       "spec_id": node.produces.spec},
            "sections": sections, "ok": overall,
        }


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
