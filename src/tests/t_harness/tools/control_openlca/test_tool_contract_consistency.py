"""P1c: v5.yaml ``needed_by`` matches tools that resolve database_name at runtime."""
from __future__ import annotations

import ast
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[5]
V5 = REPO / "harness/tools/mcp/control_openlca/v5.yaml"
MAIN = REPO / "harness/tools/mcp/control_openlca/main.py"


def _tools_with_database_name_param() -> set[str]:
    tree = ast.parse(MAIN.read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in tree.body:
        if not isinstance(node, ast.FunctionDef) or node.name.startswith("_"):
            continue
        if any(isinstance(arg, ast.arg) and arg.arg == "database_name" for arg in node.args.args):
            names.add(node.name)
    return names


def test_v5_needed_by_matches_database_identity_tools():
    raw = yaml.safe_load(V5.read_text(encoding="utf-8"))
    assert raw.get("contract_version") == 1
    needed: set[str] = set()
    for item in raw.get("requires") or []:
        needed.update(item.get("needed_by") or [])
    discovered = _tools_with_database_name_param()
    assert discovered == needed
    assert "cleanup_output" in raw.get("deny_tools", [])