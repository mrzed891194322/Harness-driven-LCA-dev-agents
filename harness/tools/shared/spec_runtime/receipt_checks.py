"""Load and run package receipt checks (offline, §3.6.4)."""
from __future__ import annotations

import importlib.util
import re
import sys
import types
from dataclasses import replace
from pathlib import Path

from backend.workflow.config import Spec

from harness.tools.shared.spec_runtime.api import CheckContext, Finding


def _ensure_spec_runtime_alias() -> None:
    if "spec_runtime.api" in sys.modules:
        return
    from harness.tools.shared.spec_runtime import api as api_mod

    root = types.ModuleType("spec_runtime")
    root.api = api_mod  # type: ignore[attr-defined]
    sys.modules["spec_runtime"] = root
    sys.modules["spec_runtime.api"] = api_mod


def _load_check(pkg_dir: Path, entry: str):
    mod_path, _, attr = entry.partition(":")
    if not mod_path or not attr:
        raise ValueError(f"bad check entry {entry!r}")
    checks_dir = pkg_dir / "checks"
    path = (pkg_dir / mod_path).resolve()
    if checks_dir.resolve() != checks_dir or not path.is_relative_to(checks_dir) or path.suffix != ".py":
        raise ValueError(f"check must be a Python module under checks/: {entry!r}")
    if not path.is_file():
        raise FileNotFoundError(path)
    _ensure_spec_runtime_alias()
    name = f"_receipt_check_{pkg_dir.name}_{attr}"
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    fn = getattr(module, attr, None)
    if not callable(fn):
        raise AttributeError(f"{entry} not callable")
    return fn


def run_outcome_checks(
    root: Path,
    spec: Spec,
    outcome: str,
    ctx: CheckContext,
) -> list[Finding]:
    """Run checks whose ``on`` includes ``outcome``."""
    from harness.tools.shared.spec_runtime.submit_tool import trusted_spec

    spec = trusted_spec(root, spec.id)
    if spec.format != "package":
        raise ValueError("expected a spec package")
    outcomes = spec.submit["outcomes"]
    owner = outcome
    if outcome not in outcomes:
        owner = next((name for name, meta in outcomes.items()
                      if meta.get("pattern") and re.fullmatch(meta["pattern"], outcome)), outcome)
    findings: list[Finding] = []
    for item in spec.checks:
        if owner not in item["on"] and outcome not in item["on"]:
            continue
        when = item.get("when") or {}
        if "node_rev_gt" in when and ctx.node.rev <= when["node_rev_gt"]:
            continue
        fn = _load_check(root / spec.path, item["entry"])
        ctx.params = item.get("with") or {}
        severity = item.get("severity", "block")
        if severity not in ("block", "warn"):
            raise ValueError(f"invalid check severity {severity!r}")
        for finding in fn(ctx):
            if isinstance(finding, dict):
                finding = Finding(**finding)
            findings.append(replace(finding, severity=severity))
    return findings
