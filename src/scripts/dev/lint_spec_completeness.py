"""Validate the prompt, usage, submit schema and check entry points of bound packages."""
from __future__ import annotations

import argparse
import ast
import json
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / "src"), str(ROOT)]

from backend.workflow import layout
from backend.workflow.config import ConfigError, list_workflows, load_node, load_workflow, parse_usage_rules
from harness.tools.shared.spec_runtime.package import load_spec_package


def package_dirs(root: Path) -> set[Path]:
    packages = {p.parent for base in layout.SPEC_SCAN_DIRS for p in (root / base).glob("*/spec.yaml")}
    nodes = {p for folder in layout.node_dirs() for p in (root / folder).glob("*.yaml")}
    fixtures = root / "src/tests/fixtures/workflows"
    for group in ("trio", "ext"):
        nodes.update((fixtures / group).glob("**/nodes/*.yaml"))

    def collect(node):
        for agent in node.agents:
            spec = node.spec_binding(root, agent)
            if spec.format == "package":
                packages.add(root / spec.path)

    for workflow in list_workflows(root):
        for node in load_workflow(root, workflow)[1]:
            collect(node)
    for path in sorted(nodes):
        collect(load_node(root, path.relative_to(root).as_posix()))
    return packages


def check_package(root: Path, folder: Path) -> None:
    path = folder / "spec.yaml"
    manifest = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(manifest, dict):
        raise ConfigError(f"{path}: expected manifest mapping")
    forbidden = {"prompt_status", "package_hash", "rules_hash"}.intersection(manifest)
    if forbidden:
        raise ConfigError(f"{path}: forbidden fields {sorted(forbidden)}")
    spec = load_spec_package(root, folder)
    if not spec.prompt_template.strip():
        raise ConfigError(f"{folder / manifest['prompt']}: empty prompt")
    if not manifest.get("usage"):
        raise ConfigError(f"{path}: missing usage")
    usage = folder / manifest["usage"]
    if not parse_usage_rules(spec.usage_template, spec_id=spec.id, source=usage):
        raise ConfigError(f"{usage}: at least one usage rule required")
    schema_path = folder / spec.submit["template"]
    if not schema_path.is_file():
        raise ConfigError(f"{schema_path}: submit template missing")
    try:
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ConfigError(f"{schema_path}: invalid submit schema: {exc}") from exc
    if not isinstance(schema, dict) or not isinstance(schema.get("properties"), dict) or not schema["properties"]:
        raise ConfigError(f"{schema_path}: expected nonempty properties mapping")
    for check in spec.checks:
        module, sep, name = check["entry"].partition(":")
        source = (folder / module).resolve()
        if not sep or not source.is_relative_to(folder) or source.suffix != ".py" or not source.is_file():
            raise ConfigError(f"{path}: invalid checks entry {check['entry']}")
        body = ast.parse(source.read_text(encoding="utf-8"), filename=str(source)).body
        if not any(isinstance(item, ast.FunctionDef) and item.name == name for item in body):
            raise ConfigError(f"{source}: missing top-level function {name}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    root = parser.parse_args().root.resolve()
    layout.append_spec_scan_dirs("src/tests/fixtures/spec_roots/ext")
    try:
        for folder in sorted(package_dirs(root)):
            check_package(root, folder)
            print(f"ok {folder.relative_to(root)}")
    except (OSError, ValueError, SyntaxError, yaml.YAMLError) as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
