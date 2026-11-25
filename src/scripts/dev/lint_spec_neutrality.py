#!/usr/bin/env python3
"""Check closed-set ownership and workflow extension neutrality (§3.13)."""
from __future__ import annotations

import argparse
import ast
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT), str(ROOT / "src")]
from backend.workflow import layout  # noqa: E402

from backend.workflow.historical_submit_audit import LEGACY_SUBMIT_KIND_ENV  # noqa: E402

HISTORIC_COMPAT_LITERALS = frozenset({
    "executor", "reviewer", "orchestrator", "done", "blocked", "redo_upstream", "assign_executor",
    "assign_reviewer", "approve", "reject", "approve_redo_upstream", "terminate",
    "orchestrate", "review-verdict", "exec-handoff",
})
AUDIT_MODULE = Path("src/backend/workflow/historical_submit_audit.py")
BASELINE = Path("src/scripts/dev/lint_baselines/spec_neutrality.txt")
WORKFLOW = Path("src/backend/workflow")
RUNTIME = Path("harness/tools/shared/spec_runtime")
CLOSED = {
    "DELIVERY_FORMS": (RUNTIME / "forms.py", "DeliveryForm", {"workspace", "receipt", "results"}),
    "OUTCOME_FLAGS": (WORKFLOW / "outcome_effects.py", "OutcomeFlag", {"delivers", "escape", "review", "forward", "redo_request"}),
    "TERMINALS": (WORKFLOW / "node_exits.py", None, {"done", "failed", "blocked", "redo_upstream"}),
    "BLOCK_KINDS": (WORKFLOW / "host_blocks.py", "BlockKind", {"review_result", "rework", "check_failure", "task", "handoff", "result", "re_review"}),
}
# These compatibility modules implement the original protocol. New extension
# values are scanned even here and throughout the entire node graph.
COMPAT_MODULES = {
    WORKFLOW / n for n in ("legacy_binding_adapter.py", "legacy_compat.py", "node_exits.py",
                            "outcome_effects.py", "host_blocks.py")
} | {AUDIT_MODULE, RUNTIME / "legacy.py", RUNTIME / "forms.py"}
GRAPH_FUNCTIONS = {"_agent_fn", "_next", "run"}


def _load_baseline_counts(root: Path) -> dict[tuple[str, str], int]:
    path = root / BASELINE
    counts = {}
    if path.is_file():
        for line in path.read_text().splitlines():
            if line.strip() and not line.startswith("#"):
                rel, literal, count = line.rsplit(":", 2)
                counts[rel, literal] = int(count)
    return counts


def _collect_literals(root: Path) -> tuple[set[str], set[str], set[str]]:
    literals = set()
    package_ids = set()
    scan_dirs = [root / rel for rel in layout.spec_scan_dirs()]
    manifests = {p for base in scan_dirs for p in base.glob("*/spec.yaml")}
    legacy_refs = {p.relative_to(root).as_posix() for base in scan_dirs for p in base.glob("*.yaml")}
    for name in ("harness", ".benchmark", "src/tests/fixtures"):
        base = root / name
        manifests.update(base.rglob("spec.yaml"))
        legacy_refs.update(p.relative_to(root).as_posix() for p in base.glob("**/specs/*.yaml"))
        literals.update(p.stem for p in base.glob("**/agents/*.yaml"))
        for path in (*base.glob("**/flows/*.yaml"), *base.glob("**/nodes/*.yaml")):
            flow = yaml.safe_load(path.read_text()) or {}
            edges = flow.get("flow", flow)
            if isinstance(edges, dict):
                literals.update(e["when"] for e in edges.get("edges", []) if e.get("when"))
    for manifest in manifests:
        spec = yaml.safe_load(manifest.read_text())
        package_ids.add(spec["id"])
        literals.update(spec["submit"]["outcomes"])
    return literals | package_ids, package_ids, legacy_refs


def _strings(node):
    return [n for n in ast.walk(node) if isinstance(n, ast.Constant) and isinstance(n.value, str)]


def _node_id_literals(tree):
    """Identify literal containers used for node identity dispatch (legacy node/spec homonyms)."""
    node_values = []
    names = set()
    for comparison in ast.walk(tree):
        if not isinstance(comparison, ast.Compare) or ast.unparse(comparison.left) not in ("node.id", "req.node.id"):
            continue
        for value in comparison.comparators:
            if isinstance(value, ast.Name):
                names.add(value.id)
            else:
                node_values.append(value)
    for stmt in tree.body:
        if isinstance(stmt, ast.Assign) and any(isinstance(t, ast.Name) and t.id in names for t in stmt.targets):
            node_values.append(stmt.value)
    return {s for value in node_values for s in _strings(value)}


def _check_closed(rel, tree):
    errors = []
    definitions = {t.id: n.value for n in tree.body if isinstance(n, ast.Assign)
                   for t in n.targets if isinstance(t, ast.Name)}
    for name, (owner, alias, expected) in CLOSED.items():
        if rel != owner:
            if any(isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store) and n.id in (name, alias)
                   for n in ast.walk(tree)):
                errors.append(f"{rel}: duplicate closed set {name}")
        else:
            node = definitions.get(alias or name)
            export = definitions.get(name)
            if alias and (export is None or ast.unparse(export) != f"get_args({alias})"):
                errors.append(f"{rel}: {name} must derive from {alias}")
            items = [s.value for s in _strings(node)] if node else []
            if set(items) != expected or len(items) != len(expected):
                errors.append(f"{rel}: invalid closed set {name}")
        for n in ast.walk(tree):
            if isinstance(n, ast.Subscript) and ast.unparse(n.value).split(".")[-1] == "Literal":
                values = {s.value for s in _strings(n)}
                if rel != owner and values == expected:
                    errors.append(f"{rel}:{n.lineno}: duplicate Literal for {name}")
                if values & expected and not values <= expected:
                    errors.append(f"{rel}:{n.lineno}: Literal extends {name}")
    return errors


def lint(root: Path = ROOT) -> list[str]:
    baseline = _load_baseline_counts(root)
    forbidden, package_ids, legacy_refs = _collect_literals(root)
    legacy_ids = {Path(ref).stem for ref in legacy_refs}
    # Legacy refs are paths, but spec.id is also available for comparisons.
    # "summary", for example, is both a legacy id and a submit field.
    overlay = root / RUNTIME / "legacy_writer_submit.json"
    fields = set(json.loads(overlay.read_text())["template_properties"]) if overlay.is_file() else set()
    node_ids = {p.stem for base in ("harness", ".benchmark", "src/tests/fixtures")
                for p in (root / base).glob("**/nodes/*.yaml")}
    node_homonyms = (legacy_ids & node_ids) - forbidden
    field_ids = (legacy_ids & fields) - forbidden
    forbidden.update(legacy_refs | (legacy_ids - field_ids))
    forbidden.add(LEGACY_SUBMIT_KIND_ENV)
    grouped = defaultdict(list)
    errors = []
    for folder in (WORKFLOW, RUNTIME, Path("harness/tools/mcp/harness_work")):
        for path in sorted((root / folder).rglob("*.py")):
            rel = path.relative_to(root)
            source = path.read_text()
            try:
                tree = ast.parse(source)
            except SyntaxError as exc:
                errors.append(f"{rel}: {exc}")
                continue
            errors.extend(_check_closed(rel, tree))
            graph = rel == WORKFLOW / "node_graph.py"
            scoped = {n for fn in ast.walk(tree) if isinstance(fn, ast.FunctionDef) and fn.name in GRAPH_FUNCTIONS
                      for n in _strings(fn)} if graph else set()
            node_literals = _node_id_literals(tree)
            parents = {child: n for n in ast.walk(tree) for child in ast.iter_child_nodes(n)}
            for n in _strings(tree):
                if rel == AUDIT_MODULE and n.value == LEGACY_SUBMIT_KIND_ENV:
                    continue
                if n.value in node_homonyms and n in node_literals:
                    continue
                if n.value in field_ids:
                    parent = parents.get(n)
                    # Named JSON keys, event projections and field lists are data, not spec selectors.
                    if isinstance(parent, ast.Dict) and n in parent.keys:
                        continue
                    if isinstance(parent, ast.Subscript) and parent.slice is n:
                        continue
                    if isinstance(parent, ast.Call) and isinstance(parent.func, ast.Attribute) and parent.func.attr == "get":
                        continue
                    if (rel == AUDIT_MODULE and isinstance(parent, ast.List)
                            and isinstance(container := parents.get(parent), ast.Dict)
                            and any(isinstance(k, ast.Constant) and k.value == "required" and v is parent
                                    for k, v in zip(container.keys, container.values))):
                        continue
                    if isinstance(parent, ast.Tuple) and len(parent.elts) > 1:
                        continue
                if n.value in forbidden or n.value in field_ids:
                    if n.value in HISTORIC_COMPAT_LITERALS and (rel in COMPAT_MODULES or (graph and n not in scoped)):
                        continue
                    grouped[str(rel), n.value].append(f"{rel}:{n.lineno}:{n.value}")

    for name, (owner, _, _) in CLOSED.items():
        if not (root / owner).is_file():
            errors.append(f"{owner}: missing owner of {name}")
    for key in sorted(grouped.keys() | baseline.keys()):
        hits = grouped[key]
        allowed = baseline.get(key, 0)
        errors.extend(hits[allowed:])
        if len(hits) < allowed:
            errors.append(f"baseline stale: {key[0]}:{key[1]} allowed {allowed}, found {len(hits)}")

    for path in (root / "src/pi-runtime/src").rglob("*"):
        if path.suffix not in (".ts", ".tsx", ".js"):
            continue
        source = path.read_text()
        names = package_ids if path.name.endswith(".test.ts") else forbidden
        for match in re.finditer(r"""(["'`])([\w./-]+)\1""", source):
            literal = match[2]
            if path.name.endswith(".test.ts") and literal in node_ids:
                continue
            if literal in names or set(Path(literal).parts) & package_ids:
                errors.append(f"{path.relative_to(root)}: extension literal {literal}")
            elif literal in field_ids and not path.name.endswith(".test.ts"):
                # JSON schema property and transcript event type.
                if not (source[match.end():].lstrip().startswith(":") or
                        re.search(r"\btype:\s*$", source[:match.start()])):
                    errors.append(f"{path.relative_to(root)}: legacy spec id {literal}")
    if (root / "harness/contracts/submit").exists():
        errors.append("harness/contracts/submit: directory must not exist")
    return errors


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=ROOT)
    errors = lint(parser.parse_args().root)
    for error in errors:
        print(error)
    raise SystemExit(bool(errors))
