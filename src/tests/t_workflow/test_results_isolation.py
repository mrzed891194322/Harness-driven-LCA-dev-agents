"""P6 results form isolation — temp dirs only."""
from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

import pytest

from backend.workflow import layout
from backend.workflow.config import ConfigError, load_node, load_spec
from backend.workflow.outcome_effects import plan_results_delivery
from backend.workflow.results import Results
from harness.tools.shared.spec_runtime.binding import compile_binding
from harness.tools.shared.spec_runtime.submit_evaluate import evaluate
from harness.tools.shared.spec_runtime.work_context import build_work_context
from tests.t_workflow.conftest import REPO, write_yaml

EXT_NODE = "src/tests/fixtures/workflows/ext/nodes/ext-node.yaml"
LIT_PKG = "src/tests/fixtures/spec_roots/ext/literature-search"


def _lit_binding(node, agent: str = "literature-searcher"):
    spec = load_spec(REPO, LIT_PKG)
    edges = [e.when for e in node.outgoing(agent) if e.when]
    return compile_binding(spec, edges, root=REPO)


def _wc(workspace: Path, node):
    binding = _lit_binding(node)
    wc = build_work_context(
        REPO,
        workspace,
        node,
        "literature-searcher",
        specs={LIT_PKG: load_spec(REPO, LIT_PKG)},
        round_no=1,
        binding_doc={"binding_hash": binding.binding_hash},
    )
    return binding, wc


def test_result_outside_area_rejected(tmp_path: Path):
    node = load_node(REPO, EXT_NODE)
    ws = tmp_path / "ws"
    (ws / "artifacts").mkdir(parents=True)
    binding, wc = _wc(ws, node)
    dec = evaluate(
        binding,
        {"status": "report", "summary": "x", "result_path": "/tmp/escape.json"},
        wc,
        check_files=True,
        mode="host",
    )
    assert not dec.ok
    assert any(f.code == "result_outside_area" for f in dec.findings)


def test_result_targets_produces_rejected(tmp_path: Path):
    node = load_node(REPO, EXT_NODE)
    ws = tmp_path / "ws"
    binding, wc = _wc(ws, node)
    prod = layout.produce_target(ws, node, "ext/summary.md")
    prod.parent.mkdir(parents=True, exist_ok=True)
    prod.write_text(json.dumps({"query": "q", "hits": []}), encoding="utf-8")
    wc["results_area"] = str(prod.parent)
    dec = evaluate(
        binding,
        {"status": "report", "summary": "x", "result_path": "summary.md"},
        wc,
        check_files=True,
        mode="host",
    )
    assert any(f.code == "result_targets_produces" for f in dec.findings)


def test_bad_schema_dual_reject(tmp_path: Path):
    node = load_node(REPO, EXT_NODE)
    ws = tmp_path / "ws"
    area = layout.results_area_dir(ws, node.id, "literature-searcher", node)
    area.mkdir(parents=True, exist_ok=True)
    (area / "literature.json").write_text(json.dumps({"query": "x"}), encoding="utf-8")
    binding, wc = _wc(ws, node)
    wc_tool = json.loads(json.dumps(wc, default=str))
    payload = {"status": "report", "summary": "x", "result_path": "literature.json"}
    assert not evaluate(binding, payload, wc, check_files=True, mode="host").ok
    assert not evaluate(binding, payload, wc_tool, check_files=True, mode="tool").ok


def test_results_excluded_from_results_view(tmp_path: Path):
    root = tmp_path / "proj"
    root.mkdir()
    ws = root / "workspace"
    art = ws / "artifacts"
    art.mkdir(parents=True)
    resdir = art / "_results" / "n" / "a"
    resdir.mkdir(parents=True)
    (resdir / "x.json").write_text("{}", encoding="utf-8")
    snap = ws / "runs" / "n" / "results" / "1-searcher-deadbeef.json"
    snap.parent.mkdir(parents=True)
    snap.write_text('{"query":"q","hits":[]}', encoding="utf-8")
    (art / "bom").mkdir(parents=True, exist_ok=True)
    (art / "bom" / "bom.md").write_text("ok", encoding="utf-8")
    view = Results(root).results()
    paths = [a["path"] for a in view["artifacts"]]
    assert not any(p == "workspace/artifacts/_results/n/a/x.json" for p in paths)
    assert not any("/runs/n/results/" in p for p in paths)


def test_read_result_file_rejects_artifacts_results(tmp_path: Path):
    root = tmp_path / "proj"
    root.mkdir()
    ws = root / "workspace"
    p = ws / "artifacts" / "_results" / "n" / "a" / "x.json"
    p.parent.mkdir(parents=True)
    p.write_text("{}", encoding="utf-8")
    r = Results(root)
    with pytest.raises(ValueError, match="_results"):
        r.read_result_file("workspace/artifacts/_results/n/a/x.json")


def test_snapshot_hash_immutable_after_source_edit(tmp_path: Path):
    node = load_node(REPO, EXT_NODE)
    ws = tmp_path / "ws"
    area = layout.results_area_dir(ws, node.id, "literature-searcher", node)
    area.mkdir(parents=True, exist_ok=True)
    src = area / "literature.json"
    src.write_text(json.dumps({"query": "q", "hits": []}), encoding="utf-8")
    snap = plan_results_delivery(
        workspace=ws,
        node_id=node.id,
        node_run_key=node.run_key,
        agent="literature-searcher",
        round_no=1,
        payload={"result_path": "literature.json"},
        results_area=str(area),
        spec_id="literature-search",
        edge_to="orchestrator",
        forward=None,
    )
    row = snap["results_row"]
    before = row["sha256"]
    src.write_text(json.dumps({"query": "mutated", "hits": []}), encoding="utf-8")
    snap_path = ws / row["snapshot_path"]
    assert hashlib.sha256(snap_path.read_bytes()).hexdigest() == before


def test_snapshot_hash_matches_forward_wrapped_bytes(tmp_path: Path):
    node = load_node(REPO, EXT_NODE)
    ws = tmp_path / "ws"
    area = layout.results_area_dir(ws, node.id, "literature-searcher", node)
    area.mkdir(parents=True, exist_ok=True)
    src = area / "literature.json"
    src.write_text(json.dumps({"query": "q", "hits": []}), encoding="utf-8")
    payload = {"result_path": "literature.json", "summary": "检索完成"}
    forward = {"tag": "result", "fields": ["summary"]}
    out = plan_results_delivery(
        workspace=ws,
        node_id=node.id,
        node_run_key=node.run_key,
        agent="literature-searcher",
        round_no=1,
        payload=payload,
        results_area=str(area),
        spec_id="literature-search",
        edge_to="calculator",
        forward=forward,
    )
    row = out["results_row"]
    blk = out["result_block"]
    snap_path = ws / row["snapshot_path"]
    snap_bytes = snap_path.read_bytes()
    file_digest = hashlib.sha256(snap_bytes).hexdigest()
    assert file_digest == row["sha256"] == blk["snapshot_sha256"]
    snap_text = snap_bytes.decode("utf-8")
    assert "_forward" in snap_text and "summary" in snap_text
    src.write_text(json.dumps({"query": "mutated", "hits": []}), encoding="utf-8")
    assert hashlib.sha256(snap_path.read_bytes()).hexdigest() == file_digest
    expect = blk["snapshot_sha256"]
    assert hashlib.sha256(snap_path.read_bytes()).hexdigest() == expect


def test_result_block_consumed_after_submit_accepted():
    from backend.workflow.host_blocks import HostBlockStore

    store = HostBlockStore()
    store.open_block(
        "result",
        target_agent="calculator",
        node_run_key="ext-node",
        source_agent="literature-searcher",
        payload_ref="runs/ext-node/results/1-literature-searcher-abcd.json",
        snapshot_sha256="a" * 64,
    )
    ids = store.consume_inbound_blocks("calculator", "ext-node", ("result",))
    assert len(ids) == 1
    blk, _ = store.to_state()
    assert blk[0]["status"] == "consumed"


def test_i2_load_fails_on_results_terminal_edge(tmp_path: Path):
    for folder in ("src/tests/fixtures/workflows/ext", "src/tests/fixtures/spec_roots/ext"):
        shutil.copytree(REPO / folder, tmp_path / folder)
    bad = tmp_path / "bad.yaml"
    write_yaml(
        bad,
        {
            "id": bad.stem,
            "requires": [],
            "produces": [],
            "agents": {
                "literature-searcher": {
                    "agent": "src/tests/fixtures/workflows/ext/agents/literature-searcher.yaml",
                }
            },
            "flow": {
                "start": "literature-searcher",
                "edges": [{"from": "literature-searcher", "when": "report", "to": "done"}],
            },
        },
    )
    with pytest.raises(ConfigError, match="I2"):
        load_node(tmp_path, "./bad.yaml")

def test_private_results_have_no_view_or_download_path(tmp_path):
    import io
    import zipfile

    ws = tmp_path / "workspace"
    public = ws / "artifacts/readme.txt"
    public.parent.mkdir(parents=True)
    public.write_text("public")
    results = Results(tmp_path)
    for index, rel in enumerate(("artifacts/_results/n/a/data.json", "runs/n/results/1-a.json",
                                 "runs/_run/artifacts/_results/n/a/data.json")):
        private = ws / rel
        private.parent.mkdir(parents=True, exist_ok=True)
        private.write_text('{"summary":"private-data"}')
        link = ws / f"artifacts/alias{index}.json"
        link.symlink_to(private)
        for path in (private, link):
            with pytest.raises(ValueError):
                results.read_result_file(str(path.relative_to(tmp_path)))
    # The verdicts reader consumes JSON content as well as directory listings.
    archive = ws / "runs/n/a/submit_round_1.json"
    archive.parent.mkdir(parents=True)
    archive.symlink_to(private)
    view = results.results()
    assert [a["path"] for a in view["artifacts"]] == ["workspace/artifacts/readme.txt"]
    assert view["records"] == view["handoffs"] == []
    with zipfile.ZipFile(io.BytesIO(results.archive_outputs())) as downloaded:
        assert downloaded.namelist() == ["artifacts/readme.txt"]


def test_result_section_at_start_of_json_prompt_is_private(tmp_path):
    results = Results(tmp_path)
    relative = "workspace/runs/_run/sessions/a/injection.json"
    mirror = tmp_path / relative
    mirror.parent.mkdir(parents=True)
    mirror.write_text(json.dumps({"user_prompt": "<result>\nprivate\n</result>"}))
    assert results.results()["records"] == []
    with pytest.raises(ValueError, match="会话注入记录"):
        results.read_result_file(relative)

    mirror.write_text(json.dumps({"user_prompt": "Use <result> as the tag name."}))
    assert [r["path"] for r in results.results()["records"]] == [relative]
    assert "<result>" in results.read_result_file(relative)["text"]
