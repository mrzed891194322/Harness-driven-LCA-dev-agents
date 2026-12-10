#!/usr/bin/env python3
"""Closed-set ownership and extension neutrality (harness-arch-v6 §3.13, I8, D20).

Closed sets have exactly one owner (message package / product package runtime / workflow package loader / host);
no other module may restate or extend them. Host code (backend workflow, spec runtime, harness_control,
pi-runtime) must not name user content: product spec ids, workflow ids, node ids, non-kind agent ids or slot
names declared under harness/ (and .benchmark/**/harness/specs). Existing hits are counted in the baseline.

Usage: lint_spec_neutrality.py [--root <dir>] [--write-baseline]
"""
from __future__ import annotations

import argparse
import ast
import re
import sys
from collections import defaultdict
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[3]
BASELINE = Path("src/scripts/dev/lint_baselines/spec_neutrality.txt")
WORKFLOW = Path("src/backend/workflow")
RUNTIME = Path("harness/tools/shared/spec_runtime")
CONTROL = Path("harness/tools/harness_control")
SCAN = (WORKFLOW, RUNTIME, CONTROL)
# name: (owner, variable, Literal alias or None, values)
CLOSED = {
    "AGENT_KINDS": (WORKFLOW / "config.py", "KINDS", None, {"orchestrator", "worker", "reviewer"}),
    "TERMINALS": (WORKFLOW / "node_exits.py", "TERMINALS", None, {"done", "failed", "blocked", "redo_upstream"}),
    "DELIVER_EXITS": (WORKFLOW / "node_exits.py", "EXITS", None, {"submit", "blocked", "redo_upstream", "failed"}),
    "BLOCK_KINDS": (WORKFLOW / "host_blocks.py", "BLOCK_KINDS", "BlockKind", {"message", "check_failure"}),
    "CONTROL_TOOLS": (WORKFLOW / "layout.py", "CONTROL_TOOLS", None, {"send", "deliver", "node_status"}),
    "SPEC_KINDS": (RUNTIME / "package.py", "KINDS", None, {"product", "message"}),
    "OUTPUT_ROLES": (RUNTIME / "package.py", "_ROLES", None, {"authority", "derived", "dir"}),
}
MESSAGE_SPEC = Path("harness/specs/message/spec.yaml")  # owner of the intent closed set (data, not code)


def _yaml(path: Path):
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return {}


def user_literals(root: Path) -> set[str]:
    """Ids that belong to user content (workflow / product packages), never to host code."""
    kinds = CLOSED["AGENT_KINDS"][3]
    out: set[str] = set()
    for manifest in [*(root / "harness/specs").glob("*/spec.yaml"), *(root / ".benchmark").glob("*/harness/specs/*/spec.yaml")]:
        data = _yaml(manifest)
        if data.get("kind") == "message":
            continue
        out.add(str(data.get("id") or manifest.parent.name))
        out.update(str(s) for s in (data.get("outputs") or {}))
    for wf in (root / "harness/workflows").glob("*/workflow.yaml"):
        out.add(wf.parent.name)
        for node in (wf.parent / "nodes").glob("*/node.yaml"):
            out.add(node.parent.name)
            out.update(p.stem for p in (node.parent / "agents").glob("*.yaml") if p.stem not in kinds)
    reserved = {"messages", "results", "_run", "status", "host"}  # D22 O7 reserved run-dir names (host-owned)
    return out - set().union(*(v[3] for v in CLOSED.values())) - reserved


def _strings(node) -> list[ast.Constant]:
    return [n for n in ast.walk(node) if isinstance(n, ast.Constant) and isinstance(n.value, str)]


def _closed_errors(rel: Path, tree) -> list[str]:
    errors = []
    defs = {t.id: n.value for n in tree.body if isinstance(n, ast.Assign) for t in n.targets if isinstance(t, ast.Name)}
    for name, (owner, var, alias, expected) in CLOSED.items():
        if rel == owner:
            node = defs.get(alias or var)
            if alias and (var not in defs or ast.unparse(defs[var]) != f"get_args({alias})"):
                errors.append(f"{rel}: {var} must derive from {alias}")
            items = [s.value for s in _strings(node)] if node is not None else []
            if set(items) != expected or len(items) != len(expected):
                errors.append(f"{rel}: invalid closed set {name}")
        for n in ast.walk(tree):
            if isinstance(n, (ast.Tuple, ast.Set, ast.List)) or (
                    isinstance(n, ast.Subscript) and ast.unparse(n.value).split(".")[-1] == "Literal"):
                values = {s.value for s in _strings(n)}
                if not values:
                    continue
                if rel != owner and values == expected and isinstance(n, (ast.Tuple, ast.Set)) and len(values) > 1:
                    if not _imports_owner(tree, owner):
                        errors.append(f"{rel}:{n.lineno}: duplicate closed set {name}")
                if isinstance(n, ast.Subscript) and values & expected and not values <= expected \
                        and len(values & expected) > 1:
                    errors.append(f"{rel}:{n.lineno}: Literal extends {name}")
    return errors


def _imports_owner(tree, owner: Path) -> bool:
    mod = ".".join(owner.with_suffix("").parts[1:] if owner.parts[0] == "src" else owner.with_suffix("").parts)
    return any(isinstance(n, ast.ImportFrom) and (n.module or "") == mod for n in ast.walk(tree))


def _baseline(root: Path) -> dict[tuple[str, str], int]:
    path = root / BASELINE
    counts = {}
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip() and not line.startswith("#"):
                rel, literal, count = line.rsplit(":", 2)
                counts[rel, literal] = int(count)
    return counts


def hits(root: Path) -> tuple[dict[tuple[str, str], list[str]], list[str]]:
    forbidden = user_literals(root)
    grouped: dict[tuple[str, str], list[str]] = defaultdict(list)
    errors: list[str] = []
    for folder in SCAN:
        for path in sorted((root / folder).rglob("*.py")):
            rel = path.relative_to(root)
            try:
                tree = ast.parse(path.read_text(encoding="utf-8"))
            except SyntaxError as exc:
                errors.append(f"{rel}: {exc}")
                continue
            errors.extend(_closed_errors(rel, tree))
            for n in _strings(tree):
                if n.value in forbidden:
                    grouped[str(rel), n.value].append(f"{rel}:{n.lineno}: extension literal {n.value}")
    pi = root / "src/pi-runtime/src"
    for path in sorted(pi.rglob("*.ts")) if pi.is_dir() else []:
        if path.name.endswith(".test.ts"):
            continue
        rel = path.relative_to(root)
        for i, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            for match in re.finditer(r"""(["'`])([\w./-]+)\1""", line):
                if match[2] in forbidden:
                    grouped[str(rel), match[2]].append(f"{rel}:{i}: extension literal {match[2]}")
    for name, (owner, *_rest) in CLOSED.items():
        if not (root / owner).is_file():
            errors.append(f"{owner}: missing owner of {name}")
    intents = (_yaml(root / MESSAGE_SPEC).get("intents") or {}) if (root / MESSAGE_SPEC).is_file() else None
    if intents is not None and set(intents) != {"dispatch", "report", "review", "blocked"}:
        errors.append(f"{MESSAGE_SPEC}: intents must be dispatch/report/review/blocked")
    for legacy in ("harness/contracts/submit", "harness/workflows/orchestrations", "harness/workflows/flows",
                   "harness/workflows/agents", "harness/workflows/nodes"):
        if (root / legacy).exists():
            errors.append(f"{legacy}: retired v5 layout must not exist")
    return grouped, errors


def lint(root: Path = ROOT) -> list[str]:
    grouped, errors = hits(root)
    baseline = _baseline(root)
    for key in sorted(grouped.keys() | baseline.keys()):
        found, allowed = grouped.get(key, []), baseline.get(key, 0)
        errors.extend(found[allowed:])
        if len(found) < allowed:
            errors.append(f"baseline stale: {key[0]}:{key[1]} allowed {allowed}, found {len(found)}")
    return errors


def write_baseline(root: Path) -> None:
    grouped, _ = hits(root)
    lines = ["# rel:literal:count (harness-arch-v6 extension literals still in host code)"]
    lines += [f"{rel}:{lit}:{len(v)}" for (rel, lit), v in sorted(grouped.items())]
    (root / BASELINE).write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--write-baseline", action="store_true")
    args = parser.parse_args()
    if args.write_baseline:
        write_baseline(args.root.resolve())
    errors = lint(args.root.resolve())
    for error in errors:
        print(error)
    raise SystemExit(bool(errors))
