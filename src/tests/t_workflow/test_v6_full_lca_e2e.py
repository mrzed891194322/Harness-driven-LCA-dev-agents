"""harness-arch-v6 §10.5: full-lca end to end with the real packages, real product gates and real harness_control."""
from __future__ import annotations

import json

from backend.workflow.config import load_workflow
from backend.workflow.inject import Injector
from backend.workflow.runner import Runner
from tests.t_workflow.fake_driver import FakeDriver
from tests.t_workflow.lca_content import lca_content

PLAN = "# 计划\n- 产品：示例\n"


def _run(root, script=None):
    wf, nodes = load_workflow(root, "full-lca")
    d = FakeDriver(root, script, content=lca_content(root))
    out = Runner(root, wf, nodes, d, prompt_builder=Injector(root)).run(plans={wf.plan_file: PLAN})
    return out, d


def test_full_lca_completes_through_all_nodes(lca_root):
    out, d = _run(lca_root)
    assert out == "completed", json.loads((lca_root / "workspace/runs/_run/manifest.json").read_text())
    nodes = []
    for n, _, _ in d.calls:
        if not nodes or nodes[-1] != n:
            nodes.append(n)
    assert nodes == ["lca-bom", "lca-mapping", "lca-report"]
    for node in nodes:
        st = json.loads((lca_root / f"workspace/runs/full-lca/{node}/status.json").read_text(encoding="utf-8"))
        assert st["status"] == "passed" and st["workflow"] == "full-lca"
        assert list((lca_root / f"workspace/runs/full-lca/{node}/messages").glob("*.json"))
    art = lca_root / "workspace/artifacts"
    assert (art / "bom/bom.json").is_file() and (art / "mapping/mapping.json").is_file()
    assert (art / "mapping/LCI").is_dir()


def test_full_lca_every_agent_sees_only_its_own_runs_dir(lca_root):
    _, d = _run(lca_root)
    for req, spec in zip(d.reqs, d.specs):
        pol = spec.permission_policy
        own = f"runs/{req.node.run_path}/{req.agent}/**"
        assert not any(g.endswith(f"runs/{req.node.run_path}/**") for g in pol.allowed_read_globs)
        if req.node.is_writer(req.agent):
            assert any(g.endswith(own) for g in pol.allowed_write_globs)
        else:
            assert pol.allowed_write_globs == []
