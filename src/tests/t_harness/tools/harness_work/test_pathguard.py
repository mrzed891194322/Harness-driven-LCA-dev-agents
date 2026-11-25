import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from harness.tools.mcp.harness_work.pathguard import PathGuard
from harness.tools.mcp.harness_work.tools.render import render
from harness.tools.mcp.harness_work.tools.scaffold import scaffold


def policy(ws, repo, *, grants=(), rev=0):
    return PathGuard({
        "WORKFLOW_WORKSPACE_ROOT": str(ws), "WORKFLOW_REPO_ROOT": str(repo),
        "WORKFLOW_ARTIFACTS_ROOT": str(ws / "artifacts"),
        "WORKFLOW_READ_GLOBS": json.dumps([str(ws) + "/**", str(repo / "harness/specs") + "/**"]),
        "WORKFLOW_WRITE_GLOBS": json.dumps([str(ws) + "/**", str(repo / "harness/specs") + "/**"]),
        "WORKFLOW_DENIED_WRITE_GLOBS": json.dumps([str(ws / "private") + "/**"]),
        "WORKFLOW_DENIED_READ_GLOBS": json.dumps([str(ws / "artifacts/_results") + "/**",
                                                   str(ws / "runs/*/results") + "/**"]),
        "WORKFLOW_RESULT_READ_GRANTS": json.dumps([str(g) + "/**" for g in grants]),
    }, rev)


def test_dynamic_browse_and_writes(tmp_path):
    base = tmp_path / "real"
    base.mkdir()
    alias = tmp_path / "alias"
    alias.symlink_to(base, target_is_directory=True)
    ws = alias / "workspace"
    art = ws / "artifacts"
    art.mkdir(parents=True)
    own = art / "_results/n/agent"
    snapshots = ws / "runs/n/results"
    guard = policy(ws, base, grants=[own, snapshots])
    for path in [ws, art, ws / "runs"]:
        assert guard.can_browse(path) and not guard.can_read(path)
    assert list(guard.entries(art)) == []
    own.mkdir(parents=True)
    for p in [art / "public", own / "output", snapshots / "snapshot", ws / "runs/old/results/private"]:
        p.parent.mkdir(exist_ok=True, parents=True)
        p.touch()
    assert guard.can_read(own / "output") and guard.can_read(snapshots / "snapshot")
    (art / "alias").symlink_to(ws / "runs/old/results/private")
    assert [x.name for x in guard.entries(art)] == ["public"]
    for path in [art / "_results", ws / "runs/old/results/private", own.parent / "other/output",
                 art / "alias", own / "../agent/output"]:
        assert not guard.can_read(path)
    outside = tmp_path / "outside"
    outside.mkdir()
    (art / "link").symlink_to(outside)
    (art / "dangling").symlink_to(outside / "missing")
    for path in [ws, art / "link/x", art / "dangling", art / "../outside", ws / "runs/n/x",
                 ws / "tmp/pi-workflow/x", ws / "private/x", base / "harness/specs/x", art / "plan/x"]:
        with pytest.raises((ValueError, OSError)):
            guard.write_target(path)
    assert guard.write_target(art / "public") == (art / "public").resolve()
    rev = policy(ws, base, rev=2)
    assert rev.write_target(art / "data/main.rev2.json") == (art / "data/main.rev2.json").resolve()
    for name in ["main.json", "main.rev1.json", "tree.rev3/file"]:
        with pytest.raises(PermissionError):
            rev.write_target(art / "data" / name)


@pytest.mark.parametrize("run_key", ["n@rev2", "n", "n@rev1"])
def test_revision_results_scaffold(tmp_path, run_key):
    ws = tmp_path / "workspace"
    ws.mkdir()
    area = ws / "artifacts/_results" / run_key / "agent"
    package = tmp_path / "harness/specs/demo"
    package.mkdir(parents=True)
    (package / "skeleton.json").write_text('{"value": 2}')
    spec = SimpleNamespace(path="harness/specs/demo", form="results",
                           result={"filename": "result.json", "skeleton": "skeleton.json"})
    guard = policy(ws, tmp_path, rev=2)
    work = SimpleNamespace(root=tmp_path, guard=guard, binding=SimpleNamespace(spec=spec),
                           context={"results_area": str(area)})
    target = area / "result.json"
    if run_key == "n@rev2":
        assert guard.write_target(target) == target
        assert scaffold(work) == {"path": str(target)}
        assert json.loads(target.read_text()) == {"value": 2}
    else:
        with pytest.raises(PermissionError):
            guard.write_target(target)
        with pytest.raises(PermissionError):
            scaffold(work)
        assert not target.exists()


def test_declared_write_locks(tmp_path):
    from harness.tools.mcp.harness_work.tools import scaffold as scaffold_module
    from unittest.mock import patch

    ws = tmp_path / "workspace"
    art = ws / "artifacts"
    art.mkdir(parents=True)
    pkg = tmp_path / "harness/specs/demo"
    pkg.mkdir(parents=True)
    (pkg / "skeleton.json").write_text('{"value": 1}')
    script = b'def render(inputs):\n    return str(inputs["source"]["value"]) + "\\n"\n'
    (pkg / "render.py").write_bytes(script)
    spec = SimpleNamespace(path="harness/specs/demo", form="workspace", outputs={
        "source": {"role": "authority", "skeleton": "skeleton.json"},
        "text": {"role": "derived", "render": "text"},
    }, render={"text": {"entry": "render.py:render", "inputs": ["source"], "sha256": hashlib.sha256(script).hexdigest()}})
    work = SimpleNamespace(root=tmp_path, guard=policy(ws, tmp_path), binding=SimpleNamespace(spec=spec),
                           context={"is_writer": True, "artifacts_root": str(art)},
                           env={"WORKFLOW_RENDER_EVENTS_FILE": str(tmp_path / "events")})
    produces = [({"output": key, "path": key}, spec) for key in spec.outputs]
    with patch.object(scaffold_module, "produce_specs", return_value=produces):
        scaffold(work, "source")
        with pytest.raises(FileExistsError):
            scaffold(work, "source")
        for slot in ["source", "other"]:
            with pytest.raises((PermissionError, ValueError)):
                render(work, slot)
        record = render(work, "text")
        assert (art / "text").read_text() == "1\n"
        assert json.loads((tmp_path / "events").read_text()) == record
        (pkg / "render.py").write_text("# changed")
        with pytest.raises(ValueError, match="hash"):
            render(work, "text")
