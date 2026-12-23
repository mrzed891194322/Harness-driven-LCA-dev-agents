"""get_model_graph must stay compact on large unit-process graphs (full-graph checks kept)."""

from __future__ import annotations

import json
import time
from types import SimpleNamespace

from harness.tools.shared.control_openlca import graph as g

CAT = "202606-harness-agent-LCA"
EP = "http://localhost:8080"


def _ref(pid: str, name: str | None = None):
    return SimpleNamespace(id=pid, name=name or f"name-{pid}")


def _link(provider: str | None, process: str | None, flow: str | None = "flow-x"):
    return SimpleNamespace(
        provider=_ref(provider) if provider else None,
        process=_ref(process) if process else None,
        flow=_ref(flow) if flow else None,
    )


def _system(ids, links, ref_process=None):
    return SimpleNamespace(
        id="ps-1",
        name="PS",
        processes=[_ref(pid) for pid in ids],
        process_links=links,
        ref_process=_ref(ref_process) if ref_process else None,
    )


def _build_large(
    n_fg: int = 5,
    n_bg: int = 15000,
    n_bg_edges: int = 120000,
    hops_per_fg: int = 8,
    broken: int = 0,
    disconnected: int = 0,
):
    fg = [f"fg-{i}" for i in range(n_fg)]
    bg = [f"bg-{i}" for i in range(n_bg)]
    links = []
    # foreground chain
    for a, b in zip(fg, fg[1:]):
        links.append(_link(a, b))
    one_hop_bg = []
    for f in fg:
        for k in range(hops_per_fg):
            target = bg[(len(one_hop_bg) * 7) % n_bg]
            one_hop_bg.append(target)
            links.append(_link(target, f))
    # background-to-background links over bg[1000:] (skip first 1-hop ones mostly)
    # background ring so every background node is connected
    for i in range(n_bg):
        links.append(_link(bg[i], bg[(i + 1) % n_bg]))
    pool = bg
    for i in range(n_bg_edges):
        links.append(_link(pool[i % len(pool)], pool[(i * 3 + 1) % len(pool)]))
    for i in range(broken):
        links.append(_link(f"ghost-{i}", fg[0]))
    ids = fg + bg + [f"iso-{i}" for i in range(disconnected)]
    categories = {pid: f"{CAT}/foreground" for pid in fg}
    for pid in bg:
        categories[pid] = "ecoinvent/x"
    return fg, set(one_hop_bg), _system(ids, links, ref_process=fg[0]), categories


def test_small_graph_returned_in_full():
    ids = ["a", "b", "c"]
    system = _system(ids, [_link("a", "b"), _link("b", "c")], ref_process="a")
    cats = {"a": CAT, "b": CAT, "c": "bg"}
    res = g.model_graph_from_product_system(
        system, EP, target_category=CAT, process_categories=cats
    )
    assert res["status"] == "success"
    assert res["truncated"] is False
    assert [n["id"] for n in res["nodes"]] == ids
    assert len(res["edges"]) == 2
    assert res["total_nodes"] == res["returned_nodes"] == 3
    assert res["total_edges"] == res["returned_edges"] == 2
    assert res["edges"][0]["provider"] == {"id": "a", "name": "name-a"}
    assert "core_process_ids" not in res
    assert res["summary"].startswith("status=success")


def test_small_graph_broken_keeps_lists():
    system = _system(["a", "b", "lonely"], [_link("a", "b"), _link(None, "b")])
    res = g.model_graph_from_product_system(system, EP, ["missing"])
    assert res["status"] == "broken"
    assert res["truncated"] is False
    assert len(res["broken_links"]) == res["broken_links_total"] == 1
    assert [n["id"] for n in res["disconnected_nodes"]] == ["lonely"]
    assert res["missing_expected_nodes"] == ["missing"]


def test_large_graph_truncated_to_core_and_one_hop():
    fg, hop_bg, system, cats = _build_large()
    expected = list(fg)
    t0 = time.perf_counter()
    res = g.model_graph_from_product_system(
        system,
        EP,
        expected,
        target_category=CAT,
        process_categories=cats,
    )
    elapsed = time.perf_counter() - t0
    size = len(json.dumps(res, ensure_ascii=False).encode())
    print(f"large graph: {elapsed:.3f}s, json {size} bytes")

    assert res["truncated"] is True
    assert res["total_nodes"] == 15005
    assert res["total_edges"] == len(system.process_links)
    assert res["returned_nodes"] == len(res["nodes"])
    assert res["returned_edges"] == len(res["edges"])

    node_ids = {n["id"] for n in res["nodes"]}
    assert set(fg) <= node_ids
    assert hop_bg <= node_ids
    assert node_ids == set(fg) | hop_bg  # no 2+ hop background nodes
    assert set(res["core_process_ids"]) == set(fg)

    core = set(fg)
    for e in res["edges"]:
        assert e["provider"]["id"] in core or e["process"]["id"] in core
    expected_kept = sum(
        1
        for link in system.process_links
        if link.provider.id in core or link.process.id in core
    )
    assert res["returned_edges"] == expected_kept
    assert res["returned_edges"] < res["total_edges"]
    # original edge index preserved
    assert res["edges"][0]["index"] == 1

    # full-graph integrity: background chain is connected, status success
    assert res["status"] == "success"
    assert res["broken_links"] == []
    assert res["disconnected_nodes"] == []
    assert res["missing_expected_nodes"] == []

    assert size < 50_000
    assert elapsed < 5


def test_large_graph_status_uses_full_graph():
    fg, hop_bg, system, cats = _build_large(broken=0, disconnected=3)
    res = g.model_graph_from_product_system(
        system, EP, target_category=CAT, process_categories=cats
    )
    assert res["truncated"] is True
    assert res["status"] == "broken"
    assert res["disconnected_nodes_total"] == 3
    assert {n["id"] for n in res["disconnected_nodes"]} == {"iso-0", "iso-1", "iso-2"}
    # isolated nodes are not returned in nodes, but still reported
    assert not any(n["id"].startswith("iso-") for n in res["nodes"])


def test_large_issue_lists_are_capped_with_totals():
    fg, hop_bg, system, cats = _build_large(broken=250, disconnected=180)
    res = g.model_graph_from_product_system(
        system, EP, target_category=CAT, process_categories=cats
    )
    assert res["status"] == "broken"
    assert res["broken_links_total"] == 250
    assert len(res["broken_links"]) == g.ISSUE_LIST_LIMIT
    assert res["disconnected_nodes_total"] == 180
    assert len(res["disconnected_nodes"]) == g.ISSUE_LIST_LIMIT
    assert "broken_links=250" in res["summary"]
    assert "disconnected_nodes=180" in res["summary"]
    assert len(json.dumps(res).encode()) < 80_000


def test_expected_and_ref_process_are_core_without_categories():
    fg, hop_bg, system, cats = _build_large()
    # No category info: foreground is only known via expected ids / ref_process.
    res = g.model_graph_from_product_system(
        system, EP, ["fg-3"], target_category=CAT
    )
    assert res["truncated"] is True
    assert set(res["core_process_ids"]) == {"fg-0", "fg-3"}  # ref_process fg-0


def test_get_model_graph_with_mock_client():
    fg, hop_bg, system, cats = _build_large()

    class Client:
        def get_descriptors(self, kind):
            return [SimpleNamespace(id=k, category=v) for k, v in cats.items()]

        def get(self, kind, uid):
            return system

        def get_all(self, kind):
            return [system]

    res = g.get_model_graph(
        "localhost", 8080, "ps-1", client=Client(), target_category=CAT
    )
    assert res["truncated"] is True
    assert res["target_category"] == CAT
    assert set(fg) <= {n["id"] for n in res["nodes"]}
    assert len(json.dumps(res).encode()) < 50_000
