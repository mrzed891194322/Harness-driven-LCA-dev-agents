"""v6 spec packages (§7.1): strict product/message package loading, render sha lock, conflicts."""
from __future__ import annotations

pytest_plugins = ["tests.t_workflow.conftest"]

import hashlib
from pathlib import Path

import pytest
import yaml

from backend.workflow.errors import ConfigError
from harness.tools.shared.spec_runtime.package import (
    load_message_package,
    load_product_package,
    load_product_spec,
    resolve_package_dir,
    scan_spec_id_conflicts,
    spec_kind,
)
from tests.t_workflow.conftest import make_spec

REPO = Path(__file__).resolve().parents[4]


def _edit(pkg, **changes):
    data = yaml.safe_load((pkg / "spec.yaml").read_text(encoding="utf-8"))
    data.update(changes)
    (pkg / "spec.yaml").write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")


def test_real_product_packages_load():
    for sid in ("lca-analysis", "lca-bom", "lca-mapping", "lca-report"):
        spec = load_product_spec(REPO, sid)
        assert spec.id == sid and spec.prompt_template.strip() and spec.checks
        assert spec_kind(REPO / "harness/specs" / sid) == "product"


def test_message_package_loads_with_role_prompts():
    msg = load_message_package(REPO)
    assert msg.id == "message" and msg.schema
    for role in ("orchestrator", "subagent", "reviewer"):
        assert (REPO / "harness/specs/message/prompts" / f"{role}.md").is_file()
    assert spec_kind(REPO / "harness/specs/message") == "message"


@pytest.mark.parametrize("changes,needle", [
    ({"delivery": {}}, "unknown fields"),
    ({"submit": {}}, "unknown fields"),
    ({"usage": "usage.yaml"}, "unknown fields"),
    ({"format": "spec-package/v1"}, "format must be"),
    ({"id": "other"}, "must match directory name"),
    ({"checks": []}, "checks must be non-empty"),
    ({"checks": [{"entry": "checks/note.py:check", "on": ["submit"]}]}, "outcome-neutral"),
    ({"checks": [{"severity": "block"}]}, "needs entry"),
    ({"checks": [{"entry": "../x.py:check"}]}, "check|escape|\\.\\."),
    ({"outputs": {"a": {"role": "authority", "schema": "template/missing.json"}}}, "schema missing"),
    ({"outputs": {"a": {"role": "derived", "derived_from": "b"}, "b": {"role": "authority"}}}, "needs a declared render"),
    ({"outputs": {"a": {"role": "authority", "skeleton": "../../x.json"}}}, "escapes package|no '..'|skeleton"),
])
def test_negative_packages(wf_root, changes, needle):
    pkg = make_spec(wf_root, "t-bad")
    _edit(pkg, **changes)
    with pytest.raises(ConfigError, match=needle):
        load_product_package(wf_root, pkg)


def test_render_sha_lock(wf_root):
    pkg = make_spec(wf_root, "t-render", outputs={"a_json": {"role": "authority"},
                                                  "a_md": {"role": "derived", "derived_from": "a_json", "render": "md"}})
    (pkg / "render").mkdir()
    script = pkg / "render/r.py"
    script.write_text("def render(inputs):\n    return 'x'\n", encoding="utf-8")
    good = hashlib.sha256(script.read_bytes()).hexdigest()
    _edit(pkg, render={"md": {"entry": "render/r.py:render", "version": "1", "inputs": ["a_json"], "sha256": good}})
    assert load_product_package(wf_root, pkg).render["md"]["sha256"] == good
    script.write_text("# tampered\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="sha256"):
        load_product_package(wf_root, pkg)


def test_resolve_and_conflict_scan(wf_root):
    make_spec(wf_root, "t-one")
    assert resolve_package_dir(wf_root, "t-one") == wf_root / "harness/specs/t-one"
    with pytest.raises(ConfigError):
        resolve_package_dir(wf_root, "harness/specs/t-one")  # ids only, no paths
    assert scan_spec_id_conflicts(wf_root) == []
