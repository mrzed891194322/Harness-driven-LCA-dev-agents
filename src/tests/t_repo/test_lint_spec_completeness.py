"""Exercise the completeness CLI with product bindings and isolated broken packages."""
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "src/scripts/dev/lint_spec_completeness.py"


def lint(root):
    return subprocess.run([sys.executable, str(SCRIPT), "--root", str(root)], text=True, capture_output=True)


def test_product_and_bound_fixture_packages():
    result = lint(ROOT)
    assert result.returncode == 0, result.stderr
    packages = {Path(line.removeprefix("ok ")).name for line in result.stdout.splitlines()}
    assert {"orchestrate", "review-verdict", "exec-handoff", "literature-search", "calc-result"} <= packages


@pytest.mark.parametrize(("fault", "message"), [
    ("prompt", "empty prompt"), ("usage_empty", "usage rule"), ("usage_placeholder", "usage rule"),
    ("deferred", "prompt_status"), ("missing_properties", "properties"), ("empty_properties", "properties"),
    ("missing_function", "missing top-level function"), ("missing_schema", "submit template missing"),
])
def test_incomplete_package(tmp_path, fault, message):
    pkg = tmp_path / "harness/specs/exec-handoff"
    shutil.copytree(ROOT / "harness/specs/exec-handoff", pkg)
    manifest = yaml.safe_load((pkg / "spec.yaml").read_text())
    schema = pkg / manifest["submit"]["template"]
    if fault == "prompt":
        (pkg / manifest["prompt"]).write_text("   ")
    elif fault.startswith("usage_"):
        (pkg / manifest["usage"]).write_text("[]" if fault == "usage_empty" else "id: stub\ntitle: stub\nitems: []")
    elif fault == "deferred":
        manifest["prompt_status"] = "deferred"
    elif fault == "missing_function":
        module = manifest["checks"][0]["entry"].split(":")[0]
        manifest["checks"][0]["entry"] = module + ":missing"
    elif fault == "missing_schema":
        schema.unlink()
    else:
        schema.write_text(json.dumps({} if fault == "missing_properties" else {"properties": {}}))
    (pkg / "spec.yaml").write_text(yaml.safe_dump(manifest))
    result = lint(tmp_path)
    assert result.returncode != 0
    assert str(pkg) in result.stderr and message in result.stderr
