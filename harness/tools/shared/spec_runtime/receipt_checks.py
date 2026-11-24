"""Load and run package receipt checks (offline, §3.6.4)."""
from __future__ import annotations

import importlib.util
import sys
import types
from pathlib import Path
from typing import Any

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
    path = pkg_dir / mod_path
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
    pkg_dir = root / spec.path
    findings: list[Finding] = []
    for item in spec.checks or []:
        on = item.get("on") or []
        if outcome not in on:
            continue
        params = item.get("with") or {}
        if params and any(ctx.params.get(k) != v for k, v in params.items()):
            continue
        entry = item.get("entry")
        if not isinstance(entry, str):
            continue
        fn = _load_check(pkg_dir, entry)
        out = fn(ctx)
        if out is None:
            out = []
        for f in out:
            if isinstance(f, Finding):
                findings.append(f)
            elif isinstance(f, dict):
                findings.append(Finding(**f))
    return findings