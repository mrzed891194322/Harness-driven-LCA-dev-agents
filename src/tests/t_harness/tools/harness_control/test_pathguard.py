"""harness_control PathGuard (v6): read grants / denied reads, symlink + traversal escapes, O7 dir/file writes, rev."""
import json

import pytest

from harness.tools.harness_control.pathguard import PathGuard


def policy(ws, repo, *, reads=(), writes=(), grants=(), deny_read=(), rev=0):
    return PathGuard({
        "WORKFLOW_WORKSPACE_ROOT": str(ws), "WORKFLOW_REPO_ROOT": str(repo),
        "WORKFLOW_ARTIFACTS_ROOT": str(ws / "artifacts"),
        "WORKFLOW_READ_GLOBS": json.dumps([str(p) for p in reads]),
        "WORKFLOW_WRITE_GLOBS": json.dumps([str(p) for p in writes]),
        "WORKFLOW_DENIED_WRITE_GLOBS": json.dumps([str(ws / "private") + "/**"]),
        "WORKFLOW_DENIED_READ_GLOBS": json.dumps([str(p) for p in deny_read]),
        "WORKFLOW_READ_GRANTS": json.dumps([str(g) for g in grants]),
    }, rev)


@pytest.fixture
def ws(tmp_path):
    base = tmp_path / "real"
    base.mkdir()
    alias = tmp_path / "alias"
    alias.symlink_to(base, target_is_directory=True)
    ws = alias / "workspace"
    (ws / "artifacts").mkdir(parents=True)
    return ws


def test_o5_runs_denied_except_own_dir_and_message_grants(ws):
    node = ws / "runs/wf/n"
    for p in ("writer/a.md", "reviewer/b.md", "messages/0001.json", "messages/files/x/c.md"):
        (node / p).parent.mkdir(parents=True, exist_ok=True)
        (node / p).write_text("x")
    deny = [str(node) + "/*/**"]
    g = policy(ws, ws.parent, reads=[f"{ws}/**"], deny_read=deny, grants=[node / "reviewer"])
    assert g.can_read(node / "reviewer/b.md")
    for p in ("writer/a.md", "messages/0001.json", "messages/files/x/c.md"):
        assert not g.can_read(node / p), p
    assert g.can_browse(node) and [e.name for e in g.entries(node)] == ["reviewer"]
    g2 = policy(ws, ws.parent, reads=[f"{ws}/**"], deny_read=deny, grants=[node / "reviewer", node / "writer/a.md"])
    assert g2.can_read(node / "writer/a.md") and not g2.can_read(node / "messages/0001.json")


def test_escapes_are_rejected(ws, tmp_path):
    art = ws / "artifacts"
    outside = tmp_path / "outside"
    outside.mkdir()
    (art / "link").symlink_to(outside)
    (art / "dangling").symlink_to(outside / "missing")
    (ws / "input/plan").mkdir(parents=True, exist_ok=True)
    g = policy(ws, ws.parent, reads=[f"{art}/**"], writes=[f"{art}/**"])
    for path in [art / "link/x", art / "dangling", art / "../outside", ws / "runs/n/x", ws / "tmp/pi-workflow/x",
                 ws / "private/x", ws / "input/plan/x"]:
        with pytest.raises((ValueError, OSError)):
            g.write_target(path)
    assert not g.can_read(art / "link/x") and not g.can_read(ws / "runs")
    assert g.write_target(art / "public") == (art / "public").resolve()


def test_o7_file_and_dir_write_grants(ws):
    art = ws / "artifacts"
    g = policy(ws, ws.parent, writes=[art / "bom/bom.json", f"{art}/mapping/LCI/**"])
    assert g.write_target(art / "bom/bom.json")
    assert g.write_target(art / "mapping/LCI") and g.write_target(art / "mapping/LCI/p/x.json")
    for p in (art / "bom/bom.md", art / "bom", art / "mapping/mapping.json", art / "mapping/LCI2/x"):
        with pytest.raises(PermissionError):
            g.write_target(p)


def test_revision_writes_only_current_rev(ws):
    art = ws / "artifacts"
    g = policy(ws, ws.parent, writes=[f"{art}/**"], rev=2)
    assert g.write_target(art / "data/main.rev2.json") == (art / "data/main.rev2.json").resolve()
    for name in ["main.json", "main.rev1.json", "tree.rev3/file"]:
        with pytest.raises(PermissionError):
            g.write_target(art / "data" / name)
