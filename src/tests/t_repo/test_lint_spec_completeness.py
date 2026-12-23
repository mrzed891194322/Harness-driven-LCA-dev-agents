"""Exercise the v6 completeness CLI on real packages and isolated broken copies."""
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


def test_real_packages_complete():
    result = lint(ROOT)
    assert result.returncode == 0, result.stderr
    packages = {Path(line.removeprefix("ok ")).name for line in result.stdout.splitlines()}
    assert packages == {"lca-analysis", "lca-bom", "lca-mapping", "lca-report", "message"}


def _copy(tmp_path, sid):
    pkg = tmp_path / "harness/specs" / sid
    shutil.copytree(ROOT / "harness/specs" / sid, pkg, ignore=shutil.ignore_patterns("__pycache__"))
    (tmp_path / "harness/workflows").mkdir(parents=True, exist_ok=True)
    return pkg, yaml.safe_load((pkg / "spec.yaml").read_text(encoding="utf-8"))


@pytest.mark.parametrize(("fault", "message"), [
    ("prompt", "empty prompt"), ("retired", "retired fields"), ("missing_function", "missing top-level function"),
    ("empty_properties", "properties"), ("missing_schema", "schema missing"),
])
def test_incomplete_product_package(tmp_path, fault, message):
    pkg, manifest = _copy(tmp_path, "lca-bom")
    schema = pkg / manifest["outputs"]["bom_json"]["schema"]
    if fault == "prompt":
        (pkg / manifest["prompt"]).write_text("   ")
    elif fault == "retired":
        manifest["prompt_status"] = "deferred"
    elif fault == "missing_function":
        manifest["checks"][0]["entry"] = manifest["checks"][0]["entry"].split(":")[0] + ":missing"
    elif fault == "missing_schema":
        schema.unlink()
    else:
        schema.write_text(json.dumps({"properties": {}}))
    (pkg / "spec.yaml").write_text(yaml.safe_dump(manifest, allow_unicode=True))
    result = lint(tmp_path)
    assert result.returncode != 0 and message in result.stderr, result.stderr


def test_message_role_prompt_required(tmp_path):
    pkg, _ = _copy(tmp_path, "message")
    (pkg / "prompts/reviewer.md").write_text("")
    result = lint(tmp_path)
    assert result.returncode != 0 and "reviewer.md" in result.stderr
