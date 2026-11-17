"""Offline tests for PCFBench ecoinvent shared library + MCP env."""

from __future__ import annotations

import json
import math
import subprocess
import sys
import urllib.request
from pathlib import Path
from unittest.mock import MagicMock

import pytest

REPO = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO))

from backend.pi_client import env as pi_env  # noqa: E402
from backend.workflow.access import compute_scope  # noqa: E402
from backend.workflow.config import load_node  # noqa: E402
from backend.workflow.pcfbench_ecoinvent_env import enrich_pcfbench_ecoinvent_binding  # noqa: E402
from harness.tools.shared.pcfbench_ecoinvent.embed import (  # noqa: E402
    encode_query,
    gemini_embed_request_target,
    set_encode_override,
)
from harness.tools.shared.pcfbench_ecoinvent.library import MaterialLibrary  # noqa: E402
from harness.tools.shared.pcfbench_ecoinvent.npy import read_float32_2d, write_float32_2d  # noqa: E402
from harness.tools.shared.pcfbench_ecoinvent.paths import default_embeddings_dir  # noqa: E402
from harness.tools.shared.pcfbench_ecoinvent.tracker import SearchMaterialTracker  # noqa: E402

PICKLIST = REPO / ".benchmark" / "lci" / "pcfbench_official" / "ecoinvent_picklist.jsonl"


@pytest.fixture
def tiny_picklist(tmp_path: Path) -> Path:
    lines = [
        {
            "activity_uuid_product_uuid": "u1",
            "activity_name": "market for alpha widget",
            "reference_product_name": "alpha widget",
            "product_information": "info a",
        },
        {
            "activity_uuid_product_uuid": "u2",
            "activity_name": "market for beta steel",
            "reference_product_name": "beta steel, unalloyed",
            "product_information": "info b",
        },
        {
            "activity_uuid_product_uuid": "u3",
            "activity_name": "market for gamma board",
            "reference_product_name": "gamma corrugated board",
            "product_information": "info c",
        },
    ]
    path = tmp_path / "pick.jsonl"
    path.write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")
    return path


@pytest.fixture
def aligned_embeddings(tmp_path: Path) -> Path:
    cache = tmp_path / "emb"
    cache.mkdir()
    vecs = [
        [1.0, 0.0, 0.0],
        [0.0, 1.0, 0.0],
        [0.0, 0.0, 1.0],
    ]
    write_float32_2d(cache / "embeddings_gemini.npy", vecs)
    (cache / "embeddings_gemini_uuids.json").write_text(
        json.dumps(["u1", "u2", "u3"]) + "\n", encoding="utf-8"
    )
    (cache / "embedding_model_gemini.txt").write_text("gemini-embedding-001\n", encoding="utf-8")
    return cache


def _lib(pick: Path, cache: Path | None = None) -> MaterialLibrary:
    return MaterialLibrary.load(pick, cache or tmp_path_no_emb(pick.parent))


def tmp_path_no_emb(parent: Path) -> Path:
    d = parent / "no_emb"
    d.mkdir(exist_ok=True)
    return d


def test_keyword_case_insensitive_file_order(tiny_picklist: Path) -> None:
    lib = _lib(tiny_picklist)
    hits = lib.search_keyword("STEEL", max_results=2)
    assert [m.reference_product_name for m in hits] == ["beta steel, unalloyed"]


def test_union_dedup_keyword_before_vector(tiny_picklist: Path, aligned_embeddings: Path) -> None:
    set_encode_override(lambda t: [1.0, 0.0, 0.0])
    try:
        lib = MaterialLibrary.load(tiny_picklist, aligned_embeddings)
        combined = lib.search_combined(
            keyword_queries=["alpha"],
            vector_queries=["query"],
            max_keyword_search_results=10,
            max_vector_search_results=2,
        )
        assert [m.activity_uuid_product_uuid for m in combined][:2] == ["u1", "u2"]
    finally:
        set_encode_override(None)


def test_vector_top_k_ordering(tiny_picklist: Path, aligned_embeddings: Path) -> None:
    set_encode_override(lambda t: [0.0, 1.0, 0.0])
    try:
        lib = MaterialLibrary.load(tiny_picklist, aligned_embeddings)
        hits = lib.search_vector("q", k=2)
        assert [m.activity_uuid_product_uuid for m in hits] == ["u2", "u1"]
    finally:
        set_encode_override(None)


def test_npy_roundtrip_matches_writer(tiny_picklist: Path, tmp_path: Path) -> None:
    cache = tmp_path / "rt"
    cache.mkdir()
    rows = [[1.0, 2.0, 3.0], [4.0, 5.0, 6.0]]
    path = cache / "embeddings_gemini.npy"
    write_float32_2d(path, rows)
    loaded = read_float32_2d(path)
    assert len(loaded) == len(rows)
    for got, want in zip(loaded, rows, strict=True):
        assert got == pytest.approx(want)


def test_tracker_repeated_queries_exact_messages(
    tiny_picklist: Path, tmp_path: Path
) -> None:
    state = tmp_path / "tracker.json"
    lib = _lib(tiny_picklist)
    tr = SearchMaterialTracker(lib, state_path=state)
    first = tr.search_materials(keyword_queries=["alpha"], vector_queries=[])
    assert first["search_results"] == ["alpha widget"]
    again = tr.search_materials(keyword_queries=["alpha"], vector_queries=[])
    assert first["search_results"] != again["search_results"]
    assert "All queries have already been executed" in str(again["search_results"])

    tr2 = SearchMaterialTracker(lib, state_path=state)
    tr2.search_materials(keyword_queries=["alpha"], vector_queries=[])
    dup = tr2.search_materials(keyword_queries=["widget"], vector_queries=[])
    assert "No new items found" in str(dup["search_results"])


def test_already_executed_notes(tiny_picklist: Path, tmp_path: Path) -> None:
    state = tmp_path / "tracker.json"
    lib = _lib(tiny_picklist)
    tr = SearchMaterialTracker(lib, state_path=state)
    tr.search_materials(keyword_queries=["alpha"], vector_queries=[])
    mixed = tr.search_materials(
        keyword_queries=["alpha", "steel"],
        vector_queries=[],
    )
    assert "already_executed_keyword_queries" in mixed
    assert "alpha" in mixed["already_executed_keyword_queries"]
    assert mixed["search_results"] == ["beta steel, unalloyed"]


def test_inspect_exact_and_empty(tiny_picklist: Path) -> None:
    tr = SearchMaterialTracker(_lib(tiny_picklist))
    rows = tr.inspect_materials(["alpha widget"])
    assert rows == [
        {"reference_product_name": "alpha widget", "product_information": "info a"}
    ]
    assert tr.inspect_materials(["nope"]) == []


def test_vector_missing_key_errors(tiny_picklist: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PCFB_ECOINVENT_KEYFILE", "/nonexistent/keyfile")
    tr = SearchMaterialTracker(_lib(tiny_picklist), keyfile=Path("/nonexistent/keyfile"))
    with pytest.raises(RuntimeError, match="Gemini credentials"):
        tr.search_materials(keyword_queries=[], vector_queries=["semantic"])


def test_keyword_only_without_key(tiny_picklist: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PCFB_ECOINVENT_KEYFILE", "/nonexistent/keyfile")
    tr = SearchMaterialTracker(_lib(tiny_picklist), keyfile=Path("/nonexistent/keyfile"))
    out = tr.search_materials(keyword_queries=["steel"], vector_queries=[])
    assert out["search_results"] == ["beta steel, unalloyed"]


def test_vector_misaligned_embeddings_errors(tiny_picklist: Path, tmp_path: Path) -> None:
    cache = tmp_path / "bad"
    cache.mkdir()
    write_float32_2d(
        cache / "embeddings_gemini.npy",
        [[1.0, 0.0], [0.0, 1.0]],
    )
    (cache / "embeddings_gemini_uuids.json").write_text(
        json.dumps(["u1", "u2"]) + "\n", encoding="utf-8"
    )
    with pytest.raises(RuntimeError, match="does not match"):
        MaterialLibrary.load(tiny_picklist, cache)


def test_tracker_state_reloaded(tiny_picklist: Path, tmp_path: Path) -> None:
    state = tmp_path / "tracker.json"
    tr = SearchMaterialTracker(_lib(tiny_picklist), state_path=state)
    tr.search_materials(keyword_queries=["alpha"], vector_queries=[])
    tr_reload = SearchMaterialTracker(_lib(tiny_picklist), state_path=state)
    out = tr_reload.search_materials(keyword_queries=["alpha"], vector_queries=[])
    assert "already been executed" in str(out["search_results"])


def test_runtime_env_forwards_gemini_key_warning(monkeypatch: pytest.MonkeyPatch) -> None:
    secret = "GEMINI_SUPER_SECRET_VALUE"
    monkeypatch.setenv("GEMINI_API_KEY", secret)
    rt = pi_env.runtime_env(REPO)
    assert rt.get("GEMINI_API_KEY") == secret


def test_key_material_not_in_runtime_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    keyfile = tmp_path / "pcf.key"
    keyfile.write_text("actual-secret-key\n", encoding="utf-8")
    monkeypatch.setenv("PCFB_ECOINVENT_KEYFILE", str(keyfile))
    rt = pi_env.runtime_env(REPO)
    assert "actual-secret-key" not in rt.values()
    assert str(keyfile.resolve()) not in rt.values()


def test_enrich_binding_sets_paths_only(tmp_path: Path) -> None:
    binding: dict = {"env": {"PYTHONPATH": str(REPO)}}
    state = tmp_path / "state.json"
    key = tmp_path / "secret.key"
    key.write_text("not-in-env\n", encoding="utf-8")
    enrich_pcfbench_ecoinvent_binding(
        binding,
        project_root=REPO,
        state_file=state,
    )
    env = binding["env"]
    assert "PCFB_ECOINVENT_PICKLIST" in env
    assert "PCFB_ECOINVENT_KEYFILE" in env
    assert env["PCFB_ECOINVENT_STATE_FILE"] == str(state.resolve())
    assert "not-in-env" not in env.values()
    assert env["PCFB_ECOINVENT_KEYFILE"] != ""
    assert "$" not in env["PCFB_ECOINVENT_KEYFILE"]


def test_embeddings_cache_not_model_readable() -> None:
    node = load_node(REPO, ".benchmark/lci/harness/workflows/nodes/lci-triage-04.yaml")
    scope = compute_scope(
        REPO,
        node,
        "executor",
        node.agents["executor"].access,
        workspace=REPO / "workspace",
    )
    cache_glob = str(default_embeddings_dir(REPO))
    assert not any(cache_glob in g for g in scope.read_globs)


def test_lci_triage_04_mcp_mounting() -> None:
    node = load_node(REPO, ".benchmark/lci/harness/workflows/nodes/lci-triage-04.yaml")
    assert node.agents["orchestrator"].tools.mcp == []
    # fourfix-business-20261117: 04 执行者与审核者加挂只读清单校验，检索 MCP 仍在。
    assert node.agents["executor"].tools.mcp == [
        "pcfbench_ecoinvent",
        "pcfbench_picklist_check",
    ]
    assert node.agents["reviewer"].tools.mcp_allow["pcfbench_ecoinvent"] == [
        "search_ecoinvent",
        "inspect_ecoinvent",
    ]
    assert node.agents["reviewer"].tools.mcp_allow["pcfbench_picklist_check"] == [
        "check_picklist",
    ]
    assert node.agents["executor"].max_turns == 100
    assert node.flow.same_tool_limit == 12


def test_lci_triage_01_no_mcp() -> None:
    node = load_node(REPO, ".benchmark/lci/harness/workflows/nodes/lci-triage-01.yaml")
    assert node.agents["executor"].tools.mcp == []


def test_encode_override_used() -> None:
    set_encode_override(lambda _: [3.0, 4.0])
    try:
        v = encode_query("x")
        norm = math.sqrt(sum(x * x for x in v))
        assert abs(norm - 1.0) < 1e-5
    finally:
        set_encode_override(None)


def test_embed_rest_shape(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    keyfile = tmp_path / "gemini.key"
    api_key = "test-api-key-value"
    keyfile.write_text(api_key + "\n", encoding="utf-8")

    captured: dict = {}

    def fake_urlopen(req: urllib.request.Request, timeout: float = 0) -> MagicMock:
        captured["url"] = req.full_url
        captured["headers"] = {k.lower(): v for k, v in req.header_items()}
        captured["body"] = req.data
        resp = MagicMock()
        resp.read.return_value = json.dumps(
            {"embedding": {"values": [1.0] + [0.0] * 767}}
        ).encode("utf-8")
        resp.__enter__ = lambda s: s
        resp.__exit__ = MagicMock(return_value=False)
        return resp

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    set_encode_override(None)
    vec = encode_query("hello\nworld", keyfile=keyfile)

    assert captured["url"] == gemini_embed_request_target()
    assert captured["headers"].get("x-goog-api-key") == api_key
    assert api_key not in (captured["body"] or b"").decode("utf-8")
    body = json.loads((captured["body"] or b"").decode("utf-8"))
    assert body["model"] == "models/gemini-embedding-001"
    assert body["outputDimensionality"] == 768
    assert body["content"]["parts"][0]["text"] == "hello world"
    assert len(vec) == 768


def test_mcp_main_imports_without_numpy() -> None:
    code = f"""
import sys
from pathlib import Path
REPO = Path({str(REPO)!r})
sys.path.insert(0, str(REPO))
from harness.tools.mcp.pcfbench_ecoinvent import main as mcp_main
assert mcp_main.mcp.name == "pcfbench_ecoinvent"
names = {{t.name for t in mcp_main.mcp._tool_manager.list_tools()}}
assert names == {{"search_ecoinvent", "inspect_ecoinvent"}}
"""
    subprocess.run(
        [sys.executable, "-c", code],
        check=True,
        cwd=REPO,
        env={**dict(**__import__("os").environ), "PYTHONPATH": str(REPO / "src")},
    )


def _write_rows(path: Path, rows: list[dict]) -> None:
    path.write_text("\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8")


def test_keyword_default_matches_explicit_25(tmp_path: Path) -> None:
    rows = [
        {
            "activity_uuid_product_uuid": f"n{i:02d}",
            "activity_name": f"market for item {i:02d}",
            "reference_product_name": f"item {i:02d}",
            "product_information": "plain",
        }
        for i in range(30)
    ]
    rows.append(
        {
            "activity_uuid_product_uuid": "info-only",
            "activity_name": "market for other good",
            "reference_product_name": "other good",
            "product_information": "item gloss",
        }
    )
    path = tmp_path / "many.jsonl"
    _write_rows(path, rows)
    lib = MaterialLibrary.load_picklist(path)
    omitted = [m.activity_uuid_product_uuid for m in lib.search_keyword("item")]
    explicit = [m.activity_uuid_product_uuid for m in lib.search_keyword("item", max_results=25)]
    assert omitted == explicit
    assert omitted == [f"n{i:02d}" for i in range(25)]
    assert "info-only" not in omitted
    assert [m.activity_uuid_product_uuid for m in lib.search_keyword("gloss")] == ["info-only"]
    assert lib.search_keyword.__kwdefaults__["max_results"] == 25
    assert lib.search_combined.__kwdefaults__["max_keyword_search_results"] == 25
    assert lib.search_combined.__kwdefaults__["max_vector_search_results"] == 10
    assert SearchMaterialTracker.search_materials.__defaults__ == (25, 10)
    from harness.tools.mcp.pcfbench_ecoinvent.main import search_ecoinvent

    assert search_ecoinvent.__defaults__ == (25, 10)


def test_keyword_intent_does_not_drop_recycled(tmp_path: Path) -> None:
    rows = [
        ("v", "sample pellet, virgin", "virgin form"),
        ("r", "sample pellet, recycled", "recycled form"),
        ("w", "sample pellet, waste", "waste flow"),
    ]
    path = tmp_path / "intent.jsonl"
    _write_rows(
        path,
        [
            {
                "activity_uuid_product_uuid": uid,
                "activity_name": f"market for {name}",
                "reference_product_name": name,
                "product_information": info,
            }
            for uid, name, info in rows
        ],
    )
    lib = MaterialLibrary.load_picklist(path)
    assert [m.activity_uuid_product_uuid for m in lib.search_keyword("sample pellet")] == ["v", "r", "w"]
    recycled = [m.activity_uuid_product_uuid for m in lib.search_keyword("recycled sample pellet")]
    assert recycled[0] == "r"
    assert recycled[1:] == ["v", "w"]
    virgin = [m.activity_uuid_product_uuid for m in lib.search_keyword("virgin sample pellet")]
    assert virgin[0] == "v" and "r" in virgin
    waste = [m.activity_uuid_product_uuid for m in lib.search_keyword("waste sample pellet")]
    assert waste[0] == "w"


def test_keyword_dedup_keeps_first_row(tmp_path: Path) -> None:
    path = tmp_path / "dup.jsonl"
    _write_rows(
        path,
        [
            {
                "activity_uuid_product_uuid": "same",
                "activity_name": "market for first sample",
                "reference_product_name": "first sample pellet",
                "product_information": "one",
            },
            {
                "activity_uuid_product_uuid": "same",
                "activity_name": "market for second sample",
                "reference_product_name": "second sample pellet",
                "product_information": "two",
            },
        ],
    )
    hits = MaterialLibrary.load_picklist(path).search_keyword("sample pellet")
    assert [m.reference_product_name for m in hits] == ["first sample pellet"]


def test_keyword_search_does_not_call_vector_encoder(
    tiny_picklist: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def _boom(*_args: object, **_kwargs: object) -> list[float]:
        raise AssertionError("vector auth called")

    monkeypatch.setattr(
        "harness.tools.shared.pcfbench_ecoinvent.library.encode_query",
        _boom,
    )
    lib = _lib(tiny_picklist)
    assert [m.reference_product_name for m in lib.search_keyword("steel")] == ["beta steel, unalloyed"]
    combined = lib.search_combined(keyword_queries=["steel"], vector_queries=[])
    assert [m.reference_product_name for m in combined] == ["beta steel, unalloyed"]


def test_real_picklist_row_count() -> None:
    n = sum(1 for line in PICKLIST.read_text(encoding="utf-8").splitlines() if line.strip())
    assert n == 2574