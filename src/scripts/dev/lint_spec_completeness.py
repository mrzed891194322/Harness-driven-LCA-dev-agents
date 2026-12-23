"""Completeness of spec packages (harness-arch-v6 §7.1, spec-package/v2).

Every harness/specs/*/spec.yaml and every product spec bound by a workflow package must: load strictly
(product or message); have a nonempty prompt (message: plus nonempty prompts/{orchestrator,subagent,reviewer}.md);
carry no retired fields (prompt_status, package_hash, rules_hash, submit, delivery, usage); have JSON schemas with a
nonempty ``properties`` mapping; and name check entries that are top-level functions.
Usage: lint_spec_completeness.py [--root <project root>]
"""
from __future__ import annotations

import argparse
import ast
import json
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / "src"), str(ROOT)]

from backend.workflow.config import ConfigError, list_workflows, load_workflow  # noqa: E402
from harness.tools.shared.spec_runtime.package import (  # noqa: E402
    PROMPT_ROLES,
    load_message_package,
    load_product_package,
    resolve_package_dir,
    spec_kind,
)

RETIRED = {"prompt_status", "package_hash", "rules_hash", "submit", "delivery", "usage"}


def package_dirs(root: Path) -> set[Path]:
    """Official harness/specs plus product specs bound by official harness/workflows only.

    Eval packages under .benchmark (workflows-v6 / specs-v6) are loadable at runtime but
    are not part of the product completeness gate.
    """
    packages = {p.parent for p in (root / "harness/specs").glob("*/spec.yaml")}
    for wid in list_workflows(root):
        if not (root / "harness/workflows" / wid / "workflow.yaml").is_file():
            continue
        for node in load_workflow(root, wid)[1]:
            packages.add(resolve_package_dir(root, node.produces.spec))
    return packages


def _schema(path: Path) -> None:
    if not path.is_file():
        raise ConfigError(f"{path}: schema missing")
    try:
        schema = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ConfigError(f"{path}: invalid schema: {exc}") from exc
    if not isinstance(schema, dict) or not isinstance(schema.get("properties"), dict) or not schema["properties"]:
        raise ConfigError(f"{path}: expected nonempty properties mapping")


def _checks(folder: Path, checks: list[dict]) -> None:
    for check in checks:
        module, sep, name = check["entry"].partition(":")
        source = (folder / module).resolve()
        if not sep or not source.is_relative_to(folder.resolve()) or source.suffix != ".py" or not source.is_file():
            raise ConfigError(f"{folder / 'spec.yaml'}: invalid checks entry {check['entry']}")
        body = ast.parse(source.read_text(encoding="utf-8"), filename=str(source)).body
        if not any(isinstance(item, ast.FunctionDef) and item.name == name for item in body):
            raise ConfigError(f"{source}: missing top-level function {name}")


def check_package(root: Path, folder: Path) -> None:
    path = folder / "spec.yaml"
    manifest = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(manifest, dict):
        raise ConfigError(f"{path}: expected manifest mapping")
    retired = RETIRED.intersection(manifest)
    if retired:
        raise ConfigError(f"{path}: retired fields {sorted(retired)}")
    kind = spec_kind(folder)
    if kind == "message":
        spec = load_message_package(root, folder)
        for role in PROMPT_ROLES:
            prompt = folder / "prompts" / f"{role}.md"
            if not prompt.is_file() or not prompt.read_text(encoding="utf-8").strip():
                raise ConfigError(f"{prompt}: empty prompt")
        _schema(folder / manifest["schema"])
    else:
        spec = load_product_package(root, folder)
        for slot, meta in spec.outputs.items():
            if meta.get("schema"):
                _schema(folder / meta["schema"])
    if not (folder / manifest.get("prompt", "prompt.md")).read_text(encoding="utf-8").strip():
        raise ConfigError(f"{folder / manifest.get('prompt', 'prompt.md')}: empty prompt")
    _checks(folder, list(spec.checks))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    root = parser.parse_args().root.resolve()
    failed = False
    try:
        folders = sorted(package_dirs(root))
    except (OSError, ValueError) as exc:
        print(exc, file=sys.stderr)
        return 1
    for folder in folders:
        try:
            check_package(root, folder)
            print(f"ok {folder.relative_to(root)}")
        except (OSError, ValueError, KeyError, SyntaxError, yaml.YAMLError) as exc:
            print(exc, file=sys.stderr)
            failed = True
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
