"""P0 提示词快照：两次生成逐字节一致，并与入库基线匹配。"""
from __future__ import annotations

import copy
import filecmp
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from backend.workflow import layout
from backend.workflow.historical_submit_audit import LEGACY_SUBMIT_TOOL_ID, LEGACY_WORK_SERVER_ENV
from harness.tools.shared.spec_runtime.binding import _binding_hash

REPO = Path(__file__).resolve().parents[3]
SCRIPT = REPO / "src/scripts/dev/snapshot_prompts.py"
COMMITTED = REPO / "src/tests/snapshots/head-50662373"
COMMITTED_BINDINGS = COMMITTED / "spec_binding"

_THREE_ROLE_WRITER_BINDINGS = frozenset(
    {
        "bom-extract-02__bom-extract-02__executor__attempt1.json",
        "bom-extract-03__bom-extract-03__executor__attempt1.json",
        "bom-extract-04__bom-extract-04__executor__attempt1.json",
        "fixture-trio__fixture-trio__executor__attempt1.json",
        "lci-mapping-04__lci-mapping-04__executor__attempt1.json",
        "lci-triage-04__lci-triage-04__executor__attempt1.json",
    }
)

_THREE_ROLE_WRITER_SYSTEMS = frozenset(
    n.replace(".json", "__system.txt") for n in _THREE_ROLE_WRITER_BINDINGS
)

_WRITING_HANDOFF_OUTCOMES = {
    "done": {"required": ["summary", "artifacts"]},
    "blocked": {"required": ["reason"]},
}

_OLD_WRITER = """# 交卷（写作者）
- 产物交付与结案**必须**调用 `mcp__lca_harness__submit`（MCP 交卷）。写完 claims 等交付物后立刻 `mcp__lca_harness__submit`；不要只落盘不交卷。
- `mcp__lca_harness__submit` 的 `artifacts`：**必须是 JSON 数组**（真 array），**禁止**先序列化成字符串再传入（否则 schema 报 `artifacts: must be array`）。
- 对比：`write` / `edit` 的 `content` 仍须是 **string**（对象先序列化成文本）——两条不要写反。
- 执行者：`status=done|blocked|redo_upstream` + 对应字段（`done` 时含 `summary` 与 `artifacts`）。未用到的参数省略，不要传 null。"""

_OLD_THIN = """# 交卷（写作者）
- `mcp__lca_harness__submit` 的 `artifacts`：**必须是 JSON 数组**（真 array），**禁止**先序列化成字符串再传入（否则 schema 报 `artifacts: must be array`）。
- 执行者：`status=done|blocked|redo_upstream` + 对应字段（`done` 时含 `summary` 与 `artifacts`）。未用到的参数省略，不要传 null。"""

_OLD_PRIMARY = """# 交卷（主 agent）
- 你是本节点**主 agent**：产物交卷**必须**调用 `mcp__lca_harness__submit`（MCP）。核对路径已齐后 `mcp__lca_harness__submit` `done`（含 `summary` 与 `artifacts`）；不要只调度不交卷。
- 编排中枢：`assign_executor` / `assign_reviewer` 派工（非终态）；`reject` 回到你后再 `assign_executor` 返工。
- **不要**用 write/edit 改交付物；写产物由 flow 中的写作者完成。
- `mcp__lca_harness__submit` 的 `artifacts`：**必须是 JSON 数组**（真 array），**禁止**先序列化成字符串再传入。
- `status=done|blocked|redo_upstream`；未用到的参数省略，不要传 null。"""

_OLD_REVIEW = """# 交卷（审核）
- 核对完毕**必须**调用 `mcp__lca_harness__submit`（MCP）提交 `verdict`；不要只读不交卷。
- 审核者：`verdict=…` 及对应字段。未用到的参数省略，不要传 null。"""

_GENERIC_SUBMIT = """# 交卷
- 本回合完成工作后**必须**调用 `mcp__lca_harness__submit`（MCP 交卷）；不要只落盘或只回复不交卷。可用取值以工具描述中的出边枚举为准。
- `mcp__lca_harness__submit` 的数组与对象参数（如 `artifacts`、`issues`、`task`）：**必须按 JSON 原生类型传入**（真 array / object），**禁止**先序列化成字符串再传入。
- 对比：`write` / `edit` 的 `content` 仍须是 **string**（对象先序列化成文本）——与交卷参数类型不要串线。
- 按所选路由取值填写对应字段；未用到的可选参数省略，不要传 null。"""

_THIN_SUBMIT = """# 交卷
- `mcp__lca_harness__submit` 的数组与对象参数（如 `artifacts`、`issues`、`task`）：**必须按 JSON 原生类型传入**（真 array / object），**禁止**先序列化成字符串再传入。
- 按所选路由取值填写对应字段；未用到的可选参数省略，不要传 null。"""

_REVIEW_BLOCK = """<spec id=review-verdict version=1.0.0 form=receipt>
本规格定义审核裁决回执契约（`delivery.form: receipt`，路由字段 `verdict`）：
- `approve`：当前交付物满足 `<plan>`、交付规格与门禁要求（可选 `summary`、`comment`；有待处理回溯请求或门禁未清零时不得 `approve`）。
- `reject`：存在必须返工的问题，必填非空数组 `issues`（每项为含非空字符串 `where`、`problem`、`expected` 的对象，可选 `comment`），宿主转发为 `<rework>`。
- `approve_redo_upstream`：仅当存在待审回溯请求且符合 `<redo_policy>` 时批准回溯（可选 `comment`）。
- `terminate`：问题无法通过本节点返工解决时终止，必填 `reason`（≥20 字，可选 `comment`）。

# 审核裁决交卷
- 核对完毕**必须**调用 `mcp__lca_harness__submit` 提交 `verdict` 及对应字段；只读审核被审交付物，不要只读不交卷。
- `reject` 时一次列全可定位的 `issues`（`where` / `problem` / `expected`），不提交 `artifacts`。
</spec>"""

_PRIMARY_BLOCK = """<spec id=orchestrate version=1.0.0 form=receipt>
本规格定义编排中枢回执契约（`delivery.form: receipt`，路由字段 `status`）：
- `assign_*`（如 `assign_executor`、`assign_reviewer` 或节点流声明的 `assign_<agent>`）：派工非终态出口；可附 `summary`，向执行或辅助角色派工时可附结构化 `task` 对象（`{goal, instructions?, focus_paths?, acceptance?}`，`goal` 必填非空字符串；仅显式传入 `task` 时宿主才转发 `<task>` 块）。
- `done`：节点终态交卷，必填 `summary` 与 `artifacts`（非空路径字符串数组）。
- `blocked`：缺关键依据无法继续时的受控逃生出口，必填 `reason`。
- `redo_upstream`：符合 `<redo_policy>` 时请求回溯上游节点，必填 `target_node`、`artifact`、`field`、`evidence`、`requested_change`。

# 编排调度与主交卷
- 你是本节点**主 agent**：只负责调度流转与汇总交卷，**不要**用 `write` / `edit` 修改交付物；写产物由 flow 中的写作者完成。
- 通过 `mcp__lca_harness__submit` 选择 `assign_*` 派工；收到审核 `reject` 后必须再次派写作者返工并重新送审，不得跳过复审直接 `done`。
- 经最新审核 `approve` 且核对目标路径齐全后，调用 `mcp__lca_harness__submit` 提交 `status=done`（含 `summary` 与 `artifacts`）；不要只调度不交卷。
</spec>"""

_F1_ROLE_LINE = (
    "- 写完后调用 `mcp__lca_harness__submit`，以 `done`（`summary` + `artifacts`）交回编排者；"
    "受阻用 `blocked`（`reason` ≥20 字）。"
)
_F1_ROLE_OLD = (
    "- **不要调用 `mcp__lca_harness__submit`**（本角色无交卷）；"
    "写完文件后结束本回合，由审核者 / 编排者继续。"
)
_F1_ROLE_OLD_SHORT = "本角色无交卷，不调用 mcp__lca_harness__submit；写完结束回合。"
_F1_ROLE_LINE_INLINE = (
    "写完后调用 `mcp__lca_harness__submit`，以 `done`（`summary` + `artifacts`）交回编排者；"
    "受阻用 `blocked`（`reason` ≥20 字）。"
)
_FIXTURE_ROLE_OLD = "- 本角色无交卷；写完结束本回合即可。"
_FIXTURE_ROLE_NEW = "- 写完后调用 `mcp__lca_harness__submit` 以 `done` 交回编排者。"
_TOOLS_OLD = (
    "- 文件工具：read、ls、grep、find、write、edit；"
    "本角色无交卷；写完产物后结束本回合即可（不要调用 mcp__lca_harness__submit）。"
)
_TOOLS_NEW = "- 文件工具：read、ls、grep、find、write、edit；完成时调用 mcp__lca_harness__submit。"

_NO_SUBMIT_PHRASES = (
    "无交卷",
    "不调用 mcp__lca_harness__submit",
    "不要调用 `mcp__lca_harness__submit`",
)

_RETIRED_SCHEMAS = {"submit_schema_artifact.json", "submit_schema_verdict.json"}
_WORK_SUBMIT = "mcp__lca_harness__submit"
_USER_SUBMIT_TOOL_FILES = frozenset({"bom-extract-01__bom-extract-01__executor__attempt1__user.txt"})

_ORCHESTRATOR = "__orchestrator__"


def _normalize_snapshot_ws_prefix(text: str) -> str:
    recorded = "/home/yuandu/Programming/wt-spec-unified-20261124/.local/spec-v21-impl/snapshot-ws/"
    return text.replace(f"{REPO}/.local/spec-v21-impl/snapshot-ws/", recorded)


def _workflow_prefix(name: str) -> str:
    parts = name.split("__")
    return f"{parts[0]}__{parts[1]}" if len(parts) >= 2 else parts[0]


def _orch_snapshot_exists(prefix: str) -> bool:
    return any(
        p.name.startswith(f"{prefix}__") and _ORCHESTRATOR in p.name
        for p in COMMITTED.iterdir()
        if p.is_file()
    )


def _pair_workflow(prefix: str) -> bool:
    if _orch_snapshot_exists(prefix):
        return False
    names = {p.name for p in COMMITTED.iterdir() if p.is_file()}
    return any(f"{prefix}__executor__" in n for n in names) and any(
        f"{prefix}__reviewer__" in n for n in names
    )


def _is_two_role_binding(name: str) -> bool:
    if not name.endswith(".json") or _ORCHESTRATOR in name:
        return False
    if "__executor__" not in name and "__reviewer__" not in name:
        return False
    return _pair_workflow(_workflow_prefix(name))


def _run_snapshot(out: Path) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env.pop(layout.WORK_SERVER_ENV, None)
    env.pop(LEGACY_WORK_SERVER_ENV, None)
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--out", str(out)],
        cwd=REPO,
        env=env,
        capture_output=True,
        text=True,
        timeout=600,
    )


def _binding_names(root: Path) -> list[str]:
    folder = root / "spec_binding"
    if not folder.is_dir():
        return []
    return sorted(p.name for p in folder.glob("*.json"))


_SPEC_HASH_KEYS = frozenset({"package_hash", "rules_hash"})


def _strip_retired_hashes_from_baseline(doc: dict) -> dict:
    d = copy.deepcopy(doc)
    spec = d.get("spec")
    if isinstance(spec, dict):
        for key in _SPEC_HASH_KEYS:
            spec.pop(key, None)
    return d


def _assert_fresh_binding_has_no_retired_hashes(doc: dict, name: str) -> None:
    spec = doc.get("spec")
    if isinstance(spec, dict):
        for key in _SPEC_HASH_KEYS:
            if key in spec:
                pytest.fail(f"fresh spec_binding must not contain spec.{key}: {name}")


def _binding_diff_message(committed: dict, fresh: dict) -> str:
    keys = sorted(set(committed) | set(fresh))
    parts = [k for k in keys if committed.get(k) != fresh.get(k)]
    return "fields differ: " + ", ".join(parts[:12])


def _recompute_binding_hash(doc: dict) -> str:
    schema = (doc.get("tool") or {}).get("input_schema") or doc.get("input_schema")
    body = {
        "route_field": doc["route_field"],
        "outcomes": doc["outcomes"],
        "input_schema": schema,
        "spec_id": doc["spec"]["id"],
    }
    return _binding_hash(body)


def _assert_three_role_writer_binding(fresh: dict, name: str) -> None:
    schema = fresh["tool"]["input_schema"]
    status = schema["properties"]["status"]
    assert status["enum"] == ["blocked", "done"], name
    assert schema["required"] == ["status"], name
    assert fresh["outcomes"] == _WRITING_HANDOFF_OUTCOMES, name
    assert fresh["binding_hash"] == _recompute_binding_hash(fresh), name


def _assert_writer_binding_rest_matches_baseline(baseline: dict, fresh: dict, name: str) -> None:
    for key in ("protocol", "agent", "node_id", "route_field"):
        if baseline.get(key) != fresh.get(key):
            pytest.fail(f"{name}: {key} drift")
    if baseline.get("spec") != fresh.get("spec"):
        pytest.fail(f"{name}: spec drift; {_binding_diff_message(baseline, fresh)}")
    tool_b, tool_f = baseline.get("tool") or {}, fresh.get("tool") or {}
    if tool_b.get("name") != tool_f.get("name"):
        pytest.fail(f"{name}: tool.name drift")


def _inject_submit_writer_block(text: str) -> str:
    if "# 交卷（写作者）" in text:
        return text
    if "指出冲突。" in text:
        needle = "- 知识库与计划冲突时，以计划为准，并在交付说明中指出冲突。\n\n"
        return text.replace(needle, needle + _GENERIC_SUBMIT + "\n\n", 1)
    needle = "- 它不会出现在提示词里"
    if needle in text:
        return text.replace(needle, _GENERIC_SUBMIT + "\n\n" + needle, 1)
    short_kb = (
        "# 知识库\n- `harness/knowledge/` 存放用户上传的参考资料（如案例研究、数据说明），只读。\n\n"
    )
    if short_kb in text:
        return text.replace(short_kb, short_kb + _GENERIC_SUBMIT + "\n\n", 1)
    return text


def _baseline_executor_system_expected(committed: str, name: str) -> str:
    t = _inject_submit_writer_block(committed)
    t = t.replace(_F1_ROLE_OLD, _F1_ROLE_LINE)
    t = t.replace(_F1_ROLE_OLD_SHORT, _F1_ROLE_LINE_INLINE)
    if "fixture-trio" in name:
        t = t.replace(_FIXTURE_ROLE_OLD, _FIXTURE_ROLE_NEW)
    t = t.replace(_TOOLS_OLD, _TOOLS_NEW)
    return t


_THIN_SYSTEMS = {
    f"{name}__{name}__executor__attempt1__system.txt"
    for name in ("bom-extract-01", "lci-mapping-01", "lci-triage-01")
}


def _system_group(name: str) -> str:
    if "__reviewer__" in name:
        return "review"
    if name in _THREE_ROLE_WRITER_SYSTEMS:
        return "trio_writer"
    if _ORCHESTRATOR in name:
        return "primary"
    if name in _THIN_SYSTEMS:
        return "thin"
    assert "__executor__" in name
    return "writer"


_WORKSPACE_PACKAGES = {
    "full-lca__lca-report": "lca-report",
    "revise-lca__lca-report-revise": "lca-report",
    "full-lca__lca-bom": "lca-bom",
    "full-lca__lca-mapping": "lca-mapping",
    "revise-lca__lca-bom-revise": "lca-bom",
    "revise-lca__lca-mapping-revise": "lca-mapping",
}


def _legacy_description(package: str) -> str:
    path = COMMITTED / f"full-lca__{package}__reviewer__attempt1__user.txt"
    section = path.read_text().split(f"<deliverable_{package}>\n", 1)[1].split(f"</deliverable_{package}>", 1)[0]
    return section.split("交付路径：", 1)[1].split("\n\n", 1)[1].split("\n\n结构摘要（", 1)[0].strip()


def _workspace_user_expected(name: str, baseline: str) -> str:
    if name.startswith("bom-extract-04__"):
        for skill in ("bom-claims-flow-04", "bom-claims-review"):
            path = f"harness/tools/skills/{skill}/SKILL.md"
            baseline = baseline.replace(f"`{path}`", f"`.benchmark/bom/{path}`")
        if "__executor__" in name or "__reviewer__" in name:
            # T1-04 fix: host lists the upload files (+notes) in <inputs>. The listing follows the
            # live (gitignored) harness/knowledge/inputs/, so it is rendered here, not frozen.
            from backend.workflow.inject import render_knowledge_inputs

            old_inputs = "<inputs>\n（本节点没有上游产物）\n</inputs>"
            assert baseline.count(old_inputs) == 1, name
            baseline = baseline.replace(old_inputs, f"<inputs>\n{render_knowledge_inputs(REPO)}\n</inputs>")
    if name.startswith("revise-lca__"):
        for stem in ("main_plan", "revise_plan"):
            baseline = baseline.replace(f"/artifacts/plan/{stem}.md`", f"/artifacts/plan/{stem}.yaml`")
    package = _WORKSPACE_PACKAGES.get(_workflow_prefix(name))
    if package is None:
        return baseline
    if package == "lca-report":
        from backend.workflow.inject import schema_summary

        folder = REPO / "harness/specs/lca-report"
        if name.startswith("revise-lca__"):
            line, = [line for line in baseline.splitlines() if line.startswith("- `") and
                     line.endswith("/report/lca_report.md`（文件，上游产物，只读）")]
            inputs = ["lca_report.json", "results.json", "lca_report.md", "raw"]
            baseline = baseline.replace(line, "\n".join(line.replace("lca_report.md", file) for file in inputs))
        path, = [line for line in baseline.splitlines() if line.startswith("交付路径：") and
                 line.endswith("/report/lca_report.md`")]
        baseline = baseline.replace(path, path.replace("lca_report.md", "lca_report.json"))
        description = _legacy_description(package)
        assert baseline.count(description) == 1
        prompt = ("交付说明见系统提示词中的 `<spec id=…>`。" if "__executor__" in name
                  else (folder / "prompt.md").read_text().strip())
        summary = schema_summary(json.loads((folder / "template/report.schema.json").read_bytes()))
        return baseline.replace(description, f"{prompt}\n\n结构摘要（完整 schema：`harness/specs/lca-report` 的 schema）：\n{summary}")
    old = f"完整 schema：`harness/specs/{package}.yaml` 的 schema"
    assert baseline.count(old) == 1
    expected = baseline.replace(old, old.replace(".yaml`", "`"))
    if "__executor__" in name:
        description = _legacy_description(package)
        assert expected.count(description) == 1
        expected = expected.replace(description, "交付说明见系统提示词中的 `<spec id=…>`。")
    return expected


def _workspace_writer_system(package: str, p8: str) -> str:
    titles = ["交卷状态选择"]
    if package == "lca-bom":
        titles += ["资料与证据来源", "清单完整性与数量基准"]
    elif package == "lca-report":
        titles += ["计算基准、比较与解释", "openLCA 红线（v5）"]
    else:
        titles += ["清单完整性与数量基准", "背景适配与前景建模", "openLCA 红线（v5）"]
    parts = re.split(r"\n\n(?=# )", p8)
    moved = []
    for title in titles:
        block, = [part for part in parts if part.startswith(f"# {title}\n")]
        parts.remove(block)
        moved.append(block)
    target = parts.index(_GENERIC_SUBMIT) + 1
    description = _legacy_description(package)
    if package == "lca-report":
        folder = REPO / "harness/specs/lca-report"
        description = (folder / "prompt.md").read_text().strip()
        status, delivery = yaml.safe_load((folder / "usage.yaml").read_text())
        assert moved[0] == f"# {status['title']}\n{status['prompt'].strip()}"
        moved.insert(1, f"# {delivery['title']}\n{delivery['prompt'].strip()}".replace("{{submit_tool}}", _WORK_SUBMIT))
    body = "\n\n".join([description, *moved])
    parts.insert(target, f"<spec id={package} version=1.0.0 form=workspace>\n{body}\n</spec>")
    return "\n\n".join(parts)


def _compare_system_prompt(name: str, committed: str, fresh: str) -> None:
    committed = committed.replace(LEGACY_SUBMIT_TOOL_ID, _WORK_SUBMIT)
    if name.startswith("revise-lca__lca-report-revise__"):
        committed = committed.replace("（格式见 `harness/tools/shared/lca_artifacts/templates/revision-report-sections.md`）",
                                      "（格式见 `harness/specs/lca-report`）")
    if name.startswith(("full-lca__", "revise-lca__")):
        committed = committed.replace("revise_plan.md", "revise_plan.yaml")
        if name.startswith("revise-lca__"):
            committed = committed.replace("`main_plan.md`", "`main_plan.yaml`")
    skill_sets = {
        "bom-extract-02": ("bom", ("bom-claims-flow-02", "bom-claims-review-02")),
        "bom-extract-04": ("bom", ("bom-claims-flow-04", "bom-claims-review")),
        "lci-mapping-04": ("lci", ("pcfbench-executor-note", "pcfbench-review-evidence",
                                   "lci-mapping-flow-04", "lci-mapping-review")),
        "lci-triage-04": ("lci", ("pcfbench-executor-note", "pcfbench-review-evidence",
                                  "lci-triage-flow-04", "lci-triage-review")),
    }
    workflow = name.split("__", 1)[0]
    if workflow in skill_sets:
        area, skills = skill_sets[workflow]
        committed = committed.replace("打开对应 `harness/tools/skills/<name>/SKILL.md`",
                                      "打开系统提示「# 工具与技能」列出的对应 SKILL.md 路径")
        for skill in skills:
            path = f"harness/tools/skills/{skill}/SKILL.md"
            committed = committed.replace(f"`{path}`", f"`.benchmark/{area}/{path}`")
    group = _system_group(name)
    if group == "trio_writer":
        expected = _baseline_executor_system_expected(committed, name)
    else:
        old, new = {
            "review": (_OLD_REVIEW, _GENERIC_SUBMIT + "\n\n" + _REVIEW_BLOCK),
            "primary": (_OLD_PRIMARY, _GENERIC_SUBMIT + "\n\n" + _PRIMARY_BLOCK),
            "thin": (_OLD_THIN, _THIN_SUBMIT),
            "writer": (_OLD_WRITER, _GENERIC_SUBMIT),
        }[group]
        assert committed.count(old) == 1, name
        expected = committed.replace(old, new, 1)
    package = _WORKSPACE_PACKAGES.get(_workflow_prefix(name))
    if package and group == "writer":
        expected = _workspace_writer_system(package, expected)
    assert fresh == expected, name


def test_spec_binding_generation_is_deterministic(tmp_path: Path):
    a, b = tmp_path / "gen_a", tmp_path / "gen_b"
    for out in (a, b):
        proc = _run_snapshot(out)
        assert proc.returncode == 0, proc.stdout + proc.stderr
    left, right = _binding_names(a), _binding_names(b)
    assert left == right
    for name in left:
        assert filecmp.cmp(a / "spec_binding" / name, b / "spec_binding" / name, shallow=False), name


@pytest.mark.skipif(not COMMITTED_BINDINGS.is_dir(), reason="committed spec_binding missing")
def test_spec_binding_matches_committed_baseline(tmp_path: Path):
    out = tmp_path / "fresh"
    proc = _run_snapshot(out)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    committed, fresh = _binding_names(COMMITTED), _binding_names(out)
    assert committed == fresh
    for name in committed:
        baseline = _strip_retired_hashes_from_baseline(
            json.loads((COMMITTED_BINDINGS / name).read_text(encoding="utf-8"))
        )
        fresh_doc = json.loads((out / "spec_binding" / name).read_text(encoding="utf-8"))
        assert fresh_doc["tool"]["name"] == "submit", name
        _assert_fresh_binding_has_no_retired_hashes(fresh_doc, name)
        package = _WORKSPACE_PACKAGES.get(_workflow_prefix(name))
        if package and "__executor__" in name:
            from backend.workflow.config import load_spec
            from harness.tools.shared.spec_runtime.binding import compile_binding

            path = f"harness/specs/{package}"
            contract = compile_binding(load_spec(REPO, path), ["done", "blocked", "redo_upstream"], root=REPO)
            baseline["spec"] = dict(id=package, path=path, version="1.0.0", form="workspace", review_target=False)
            baseline["outcomes"] = contract.outcomes
            baseline["tool"]["input_schema"] = contract.input_schema
            baseline["binding_hash"] = _recompute_binding_hash(baseline)
            assert fresh_doc == baseline, name
            continue
        if name in _THREE_ROLE_WRITER_BINDINGS:
            _assert_three_role_writer_binding(fresh_doc, name)
            _assert_writer_binding_rest_matches_baseline(baseline, fresh_doc, name)
            continue
        if baseline != fresh_doc:
            role = "two-role" if _is_two_role_binding(name) else "spec_binding"
            pytest.fail(f"{role} drift: {name}; {_binding_diff_message(baseline, fresh_doc)}")


def test_snapshot_generation_is_deterministic(tmp_path: Path):
    a, b = tmp_path / "gen_a", tmp_path / "gen_b"
    for out in (a, b):
        proc = _run_snapshot(out)
        assert proc.returncode == 0, proc.stdout + proc.stderr
    left = sorted(f.name for f in a.iterdir() if f.is_file())
    right = sorted(f.name for f in b.iterdir() if f.is_file())
    assert left == right
    for name in left:
        assert filecmp.cmp(a / name, b / name, shallow=False), name


@pytest.mark.skipif(not COMMITTED.is_dir(), reason="committed snapshot tree missing")
def test_snapshot_matches_committed_baseline(tmp_path: Path):
    out = tmp_path / "fresh"
    proc = _run_snapshot(out)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    committed_names = {p.name for p in COMMITTED.iterdir() if p.is_file()}
    fresh_names = {p.name for p in out.iterdir() if p.is_file()}
    assert committed_names - _RETIRED_SCHEMAS == fresh_names
    for name in sorted(fresh_names):
        if name == "manifest.json":
            manifest = json.loads((COMMITTED / name).read_bytes())
            manifest["files"] = [file for file in manifest["files"] if file not in _RETIRED_SCHEMAS]
            assert json.loads((out / name).read_bytes()) == manifest
            continue
        if name.endswith("__user.txt"):
            fresh = (out / name).read_bytes().decode("utf-8")
            baseline = (COMMITTED / name).read_bytes().decode("utf-8")
            assert _normalize_snapshot_ws_prefix(fresh) == _workspace_user_expected(name, baseline).replace(LEGACY_SUBMIT_TOOL_ID, _WORK_SUBMIT), name
            continue
        if name.endswith("__system.txt"):
            _compare_system_prompt(
                name,
                (COMMITTED / name).read_text(encoding="utf-8"),
                (out / name).read_text(encoding="utf-8"),
            )
            continue
        if not filecmp.cmp(COMMITTED / name, out / name, shallow=False):
            pytest.fail(f"snapshot drift: {name}")


def test_system_whitelist_covers_five_disjoint_groups():
    from collections import Counter

    groups = Counter(_system_group(p.name) for p in COMMITTED.glob("*__system.txt"))
    assert groups == {"review": 20, "writer": 15, "trio_writer": 6, "primary": 6, "thin": 3}


@pytest.mark.skipif(not COMMITTED.is_dir(), reason="committed snapshot tree missing")
def test_fresh_system_prompts_no_no_submit_contradiction(tmp_path: Path):
    """F6: 新鲜 system 不得再宣称本角色无交卷 / 勿调用 submit。"""
    out = tmp_path / "fresh"
    proc = _run_snapshot(out)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    for path in sorted(out.glob("*__system.txt")):
        text = path.read_text(encoding="utf-8")
        for phrase in _NO_SUBMIT_PHRASES:
            assert phrase not in text, f"{path.name} contains {phrase!r}"


def test_fresh_tool_names_and_snapshot_inventory(tmp_path: Path):
    out = tmp_path / "fresh"
    proc = _run_snapshot(out)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    files = {p.relative_to(out) for p in out.rglob("*") if p.is_file()}
    assert files == {p.relative_to(COMMITTED) for p in COMMITTED.rglob("*")
                     if p.is_file() and p.name not in _RETIRED_SCHEMAS}
    assert len(files) == 151 and len(_binding_names(out)) == 50
    users = {p.name for p in out.glob("*__user.txt")}
    assert len(users) == 50 and _USER_SUBMIT_TOOL_FILES <= users
    assert len(list(out.glob("*__system.txt"))) == 50
    for path in out.glob("*.txt"):
        text = path.read_text()
        assert LEGACY_SUBMIT_TOOL_ID not in text and "{{submit_tool}}" not in text, path
        assert all(phrase not in text for phrase in _NO_SUBMIT_PHRASES), path
        expected = path.name.endswith("__system.txt") or path.name in _USER_SUBMIT_TOOL_FILES
        assert (_WORK_SUBMIT in text) is expected, path
