"""T1-04 harness fix: host-listed upload files (+upload notes), blocked re-dispatch, flow, submit text."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from backend.workflow.config import load_spec, load_workflow
from backend.workflow.inject import Injector, render_knowledge_inputs
from harness.tools.shared.spec_runtime.binding import binding_document, compile_binding
from harness.tools.shared.spec_runtime.submit_tool import submit_tool_descriptor
from tests.t_workflow.conftest import REPO

INPUTS = "harness/knowledge/inputs"
_IGNORE = shutil.ignore_patterns("__pycache__", "*.pyc")


def _inputs(root: Path, files: dict[str, str], notes: dict[str, str] | None = None) -> Path:
    folder = root / INPUTS
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "README.md").write_text("index", encoding="utf-8")
    for name, body in files.items():
        (folder / name).write_text(body, encoding="utf-8")
    (folder / "reference-notes.json").write_text(json.dumps(notes or {}, ensure_ascii=False), encoding="utf-8")
    return folder


@pytest.fixture
def bom_root(tmp_path: Path) -> Path:
    """Copy of the product harness + .benchmark harness, with a private knowledge/inputs dir."""
    root = tmp_path / "proj"
    for name in ("rules", "specs", "tools", "workflows", "plan-templates"):
        if (REPO / "harness" / name).is_dir():
            shutil.copytree(REPO / "harness" / name, root / "harness" / name, ignore=_IGNORE)
    for rel in (".benchmark/bom/harness", ".benchmark/lci/harness", ".benchmark/schemas"):
        if (REPO / rel).is_dir():
            shutil.copytree(REPO / rel, root / rel, ignore=_IGNORE)
    (root / "workspace").mkdir()
    return root


def _block(text: str, tag: str) -> str:
    start = text.index(f"<{tag}>")
    return text[start:text.index(f"</{tag}>", start)]


# ---- render_knowledge_inputs: the three listing cases ----

def test_single_file_without_note(tmp_path):
    _inputs(tmp_path, {"reference.md": "doc"})
    body = render_knowledge_inputs(tmp_path)
    assert "上传资料都在 `harness/knowledge/inputs/` 里" in body
    assert "不能 ls/find/grep 列出" in body
    assert "- `harness/knowledge/inputs/reference.md`" in body
    assert "上传注释" not in body
    assert "reference-notes.json" not in body and "README.md" not in body
    assert "offset" in body


def test_single_file_with_note(tmp_path):
    _inputs(tmp_path, {"reference.md": "doc"}, {"reference.md": "只看第 3 节表 2\n忽略附录"})
    body = render_knowledge_inputs(tmp_path)
    lines = body.splitlines()
    i = lines.index("- `harness/knowledge/inputs/reference.md`")
    assert lines[i + 1:i + 4] == ["  上传注释：", "    只看第 3 节表 2", "    忽略附录"]


def test_multiple_files_partial_notes(tmp_path):
    _inputs(
        tmp_path,
        {"reference.md": "doc", "appendix.csv": "a,b", "z-extra.txt": "z"},
        {"appendix.csv": "单位为 kg/年", "reference.md": "   ", "bom/other.json": "其他类型的注释"},
    )
    body = render_knowledge_inputs(tmp_path)
    lines = body.splitlines()
    files = [line for line in lines if line.startswith("- `")]
    assert files == [
        "- `harness/knowledge/inputs/appendix.csv`",
        "- `harness/knowledge/inputs/reference.md`",
        "- `harness/knowledge/inputs/z-extra.txt`",
    ]
    i = lines.index(files[0])
    assert lines[i + 1:i + 3] == ["  上传注释：", "    单位为 kg/年"]
    assert lines[lines.index(files[1]) + 1] == files[2]  # blank note → no empty paragraph
    assert body.count("上传注释") == 1 and "其他类型的注释" not in body


def test_listing_matches_pathguard_allowlist(tmp_path):
    from backend.workflow import layout

    _inputs(tmp_path, {"reference.md": "doc", "appendix.csv": "x"})
    allow = {Path(p).relative_to(tmp_path).as_posix() for p in layout.bom_extract_knowledge_read_paths(tmp_path)}
    body = render_knowledge_inputs(tmp_path)
    listed = {line[3:-1] for line in body.splitlines() if line.startswith("- `")}
    assert listed == allow - {f"{INPUTS}/reference-notes.json"}


# ---- injector integration (bom-extract-04 only; executor + reviewer) ----

def _render(root, agent, attempt=1, context=None, workflow="bom-extract-04"):
    _, nodes = load_workflow(root, workflow)
    node = nodes[0]
    specs = {p.spec: load_spec(root, p.spec) for p in node.produces}
    return Injector(root)(node, agent, attempt, None, specs, context)


@pytest.mark.parametrize("agent", ["executor", "reviewer"])
def test_executor_and_reviewer_see_inputs_and_note(bom_root, agent):
    _inputs(bom_root, {"reference.md": "doc"}, {"reference.md": "表格按行读"})
    block = _block(_render(bom_root, agent), "inputs")
    assert "本节点没有上游产物" not in block
    assert "`harness/knowledge/inputs/reference.md`" in block
    assert "表格按行读" in block


@pytest.mark.parametrize("agent", ["executor", "reviewer"])
def test_executor_and_reviewer_without_note(bom_root, agent):
    _inputs(bom_root, {"reference.md": "doc"})
    block = _block(_render(bom_root, agent), "inputs")
    assert "`harness/knowledge/inputs/reference.md`" in block and "上传注释" not in block


def test_orchestrator_and_other_tiers_unchanged(bom_root):
    _inputs(bom_root, {"reference.md": "doc"}, {"reference.md": "注释"})
    orch = _block(_render(bom_root, "orchestrator"), "inputs")
    assert "本节点没有上游产物" in orch and "上传资料" not in orch
    t103 = _render(bom_root, "executor", workflow="bom-extract-03")
    assert "上传资料都在" not in t103 and "<previous_blocked>" not in t103


def test_blocked_redispatch_carries_reason_and_files(bom_root):
    _inputs(bom_root, {"reference.md": "doc"})
    reason = "原文目录无法列出，找不到 knowledge 原文，无法抽取。"
    last = {"executor": {"status": "blocked", "reason": reason},
            "orchestrator": {"status": "assign_executor", "summary": "重派"}}
    text = _render(bom_root, "executor", 2, {"last": last})
    block = _block(text, "previous_blocked")
    assert reason in block and "`harness/knowledge/inputs/reference.md`" in block
    assert "再次 blocked 节点即失败" in block
    assert text.index("<inputs>") < text.index("<previous_blocked>")
    # first attempt / after done / reviewer: no section
    assert "<previous_blocked>" not in _render(bom_root, "executor", 1, {"last": last})
    done = {"executor": {"status": "done", "summary": "s", "artifacts": ["x"]}}
    assert "<previous_blocked>" not in _render(bom_root, "executor", 3, {"last": done})
    assert "<previous_blocked>" not in _render(bom_root, "reviewer", 2, {"last": last})


# ---- flow + submit description ----

def test_bom_extract_04_flow_blocked_max_1_shared_default_untouched():
    _, nodes = load_workflow(REPO, "bom-extract-04")
    edges = {(e.from_, e.when): e.max for e in nodes[0].flow.edges}
    assert edges[("executor", "blocked")] == 1
    for wf in ("bom-extract-03", "lci-triage-04", "lci-mapping-04"):
        _, other = load_workflow(REPO, wf)
        assert {(e.from_, e.when): e.max for e in other[0].flow.edges}[("executor", "blocked")] == 3, wf


def test_bom_extract_04_flow_equals_default_except_blocked():
    import yaml

    default = yaml.safe_load((REPO / "harness/workflows/flows/default-trio.yaml").read_text(encoding="utf-8"))
    _, nodes = load_workflow(REPO, "bom-extract-04")
    got = [(e.from_, e.when, e.to, e.max) for e in nodes[0].flow.edges]
    want = [(e["from"], e.get("when"), e["to"], 1 if (e["from"], e.get("when")) == ("executor", "blocked")
             else e.get("max")) for e in default["edges"]]
    assert got == want and nodes[0].flow.start == default["start"]


def test_submit_description_lists_fields_per_route():
    _, nodes = load_workflow(REPO, "bom-extract-04")
    node = nodes[0]
    docs = {a: binding_document(REPO, node, a) for a in ("orchestrator", "executor", "reviewer")}
    ex = docs["executor"]["tool"]["description"]
    assert "status=done：必填 summary, artifacts" in ex
    assert "status=blocked：必填 reason(≥20字)" in ex
    orch = docs["orchestrator"]["tool"]["description"]
    assert "status=assign_reviewer：无必填；可选 summary" in orch
    rev = docs["reviewer"]["tool"]["description"]
    assert "verdict=reject：必填 issues([{where, problem, expected}])；可选 comment" in rev
    for agent, doc in docs.items():
        spec = node.spec_binding(REPO, agent)
        binding = compile_binding(spec, list(doc["outcomes"]), root=REPO)
        assert submit_tool_descriptor(binding)["description"] == doc["tool"]["description"]
        assert binding.binding_hash == doc["binding_hash"]  # description is not hashed
