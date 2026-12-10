#!/usr/bin/env python3
"""AST lint for harness/specs/**/checks/*.py (§3.6.4; harness-arch-v6 I8).

I8: a product check sees files only. It may read ``ctx.outputs / inputs / rev / workspace / repo_root /
knowledge / params`` (``ProductCheckContext``) and nothing about roles, rounds, exits or review state; reading
the process environment (``os.environ`` / ``os.getenv``) is forbidden too.
"""
from __future__ import annotations

import argparse
import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SCAN_ROOT = ROOT / "harness" / "specs"

FORBIDDEN_MODULES = frozenset({
    "socket",
    "subprocess",
    "requests",
    "olca_ipc",
    "control_openlca",
})
FORBIDDEN_ATTRS = frozenset({"system"})
_FORBIDDEN_ATTRS = FORBIDDEN_ATTRS | frozenset({"getenv", "environ", "putenv"})


def _ctx_fields() -> frozenset[str]:
    """Public fields, properties and helpers of ProductCheckContext (the only thing a check may touch)."""
    import dataclasses

    sys.path[:0] = [str(ROOT / "src"), str(ROOT)]
    from harness.tools.shared.spec_runtime.api import ProductCheckContext

    names = {f.name for f in dataclasses.fields(ProductCheckContext)}
    names |= {n for n in dir(ProductCheckContext) if not n.startswith("_")}
    return frozenset(names)


CTX_FIELDS = _ctx_fields()
ALLOWED_TOP = frozenset({"jsonschema", "spec_runtime", "spec_runtime.api", "__future__"})

try:
    _STDLIB = set(sys.stdlib_module_names)
except AttributeError:  # pragma: no cover
    _STDLIB = set()


def _allowed_module(name: str) -> bool:
    top = name.split(".")[0]
    if top in ALLOWED_TOP:
        return True
    if top in FORBIDDEN_MODULES:
        return False
    if _STDLIB and top in _STDLIB:
        return True
    if not _STDLIB:
        return top not in FORBIDDEN_MODULES
    return False


def _check_file(path: Path) -> list[str]:
    src = path.read_text(encoding="utf-8")
    try:
        tree = ast.parse(src, filename=str(path))
    except SyntaxError as exc:
        return [f"{path}: syntax error: {exc}"]
    errors: list[str] = []
    ctx_names = {fn.args.args[0].arg for fn in ast.walk(tree)
                 if isinstance(fn, ast.FunctionDef) and fn.args.args and fn.args.args[0].arg in ("ctx", "context")}
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in ctx_names:
            if node.attr not in CTX_FIELDS:
                errors.append(f"{path}:{node.lineno}: I8: ctx.{node.attr} is not a ProductCheckContext field")
        if (isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "os"
                and node.attr in ("environ", "getenv")):
            errors.append(f"{path}:{node.lineno}: I8: checks must not read the environment (os.{node.attr})")
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".")[0]
                if top in FORBIDDEN_MODULES:
                    errors.append(f"{path}:{node.lineno}: forbidden import {alias.name}")
                elif not _allowed_module(alias.name):
                    errors.append(f"{path}:{node.lineno}: disallowed import {alias.name}")
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            if mod and not _allowed_module(mod):
                errors.append(f"{path}:{node.lineno}: disallowed import from {mod}")
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if isinstance(node.func.value, ast.Name) and node.func.value.id == "os":
                if node.func.attr in _FORBIDDEN_ATTRS:
                    errors.append(f"{path}:{node.lineno}: forbidden os.{node.func.attr}")
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "open":
            mode = "r"
            if len(node.args) >= 2:
                if isinstance(node.args[1], ast.Constant) and isinstance(node.args[1].value, str):
                    mode = node.args[1].value
            for kw in node.keywords:
                if kw.arg == "mode" and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                    mode = kw.value.value
            if any(flag in mode for flag in ("w", "a", "x", "+")):
                errors.append(f"{path}:{node.lineno}: write-mode open forbidden")
    return errors


def lint(root: Path | None = None) -> list[str]:
    base = root or SCAN_ROOT
    if not base.is_dir():
        return []
    errors: list[str] = []
    for path in sorted(base.rglob("checks/*.py")):
        errors.extend(_check_file(path))
    return errors


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root", type=Path, default=SCAN_ROOT)
    args = p.parse_args(argv)
    errors = lint(args.root)
    if errors:
        for line in errors:
            print(line, file=sys.stderr)
        return 1
    print(f"lint_spec_checks: ok ({args.root})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())