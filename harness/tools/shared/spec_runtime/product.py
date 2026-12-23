"""Product spec evaluation: files only (harness-arch-v6 §7.2, I1, I8).

One entry point for the host (``deliver exit=submit``), the ``spec_validate`` helper, the CLI and tests:
``check_product(root, spec, outputs={slot: path}, inputs={slot: path | None}, workspace=..., repo_root=...)``.
"""
from __future__ import annotations

import importlib.util
import json
import sys
import types
from dataclasses import replace
from pathlib import Path

import jsonschema
import yaml

from harness.tools.shared.spec_runtime.api import Finding, GateResult, OutputReaders, ProductCheckContext
from harness.tools.shared.spec_runtime.digest import outputs_digest
from harness.tools.shared.spec_runtime.package import ProductSpec, _rel_pkg


def _ensure_spec_runtime_alias() -> None:
    """Check scripts import ``spec_runtime.api``; map it to this package's module."""
    if "spec_runtime.api" in sys.modules:
        return
    from harness.tools.shared.spec_runtime import api as api_mod

    root = types.ModuleType("spec_runtime")
    root.api = api_mod  # type: ignore[attr-defined]
    sys.modules["spec_runtime"] = root
    sys.modules["spec_runtime.api"] = api_mod


def load_check(pkg_dir: Path, entry: str):
    mod_path, _, attr = entry.partition(":")
    checks_dir = (pkg_dir / "checks").resolve()
    path = (pkg_dir / mod_path).resolve()
    if not mod_path or not attr or not path.is_relative_to(checks_dir) or path.suffix != ".py":
        raise ValueError(f"check must be a Python module under checks/: {entry!r}")
    _ensure_spec_runtime_alias()
    name = f"_product_check_{pkg_dir.name}_{path.stem}_{attr}".replace("-", "_")
    module_spec = importlib.util.spec_from_file_location(name, path)
    if module_spec is None or module_spec.loader is None:
        raise ImportError(path)
    module = importlib.util.module_from_spec(module_spec)
    module_spec.loader.exec_module(module)
    fn = getattr(module, attr, None)
    if not callable(fn):
        raise AttributeError(f"{entry} not callable")
    return fn


def rev_of(paths: dict[str, Path]) -> int:
    """Revision read from the ``.rev<N>`` suffix of the resolved output paths (a file attribute only)."""
    from backend.workflow.revisions import split

    revs = {split(p.name)[1] for p in paths.values()}
    return max(revs, default=0)


def _parse_error(path: Path) -> str | None:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return f"无法读取：{exc}"
    if not text.strip():
        return "文件为空"
    try:
        if path.suffix.lower() == ".json":
            json.loads(text)
        elif path.suffix.lower() in (".yaml", ".yml"):
            yaml.safe_load(text)
    except (json.JSONDecodeError, yaml.YAMLError) as exc:
        return f"无法解析：{exc}"
    return None


def _slot_shape(slot: str, meta: dict, target: Path) -> str | None:
    if target.is_symlink():
        return "不得是符号链接"
    if not target.exists():
        return "不存在"
    if meta.get("role") == "dir" or target.is_dir():
        if not target.is_dir():
            return "应为目录"
        files = [p for p in target.rglob("*") if p.is_file()]
        if any(p.is_symlink() for p in target.rglob("*")):
            return "目录内不得有符号链接"
        if not files:
            return "目录为空"
        for file in files:
            reason = _parse_error(file)
            if reason:
                return f"{file.name} {reason}"
        return None
    return _parse_error(target)


def output_schema(root: Path, spec: ProductSpec, slot: str) -> dict | None:
    ref = spec.outputs[slot].get("schema")
    if not ref:
        return None
    return json.loads(_rel_pkg(root / spec.path, str(ref)).read_text(encoding="utf-8"))


def _schema_findings(root: Path, spec: ProductSpec, outputs: dict[str, Path], base: Path | None) -> list[Finding]:
    findings: list[Finding] = []
    for slot, target in outputs.items():
        meta = spec.outputs.get(slot) or {}
        reason = _slot_shape(slot, meta, target)
        if reason:
            findings.append(Finding("produce_invalid", "block", f"交付物 {slot}（{_rel(target, base)}）: {reason}", path=str(target)))
            continue
        schema = output_schema(root, spec, slot)
        if schema is None:
            continue
        files = [target] if target.is_file() else sorted(target.rglob("*.json"))
        for file in files:
            if file.suffix.lower() != ".json":
                continue
            data = json.loads(file.read_text(encoding="utf-8"))
            for err in jsonschema.Draft202012Validator(schema).iter_errors(data):
                where = "/".join(str(p) for p in err.absolute_path) or "(根)"
                findings.append(Finding("schema_validation", "block", f"{_rel(file, base)} {where}: {err.message}",
                                        path=str(file)))
    return findings


def _rel(path: Path, base: Path | None) -> str:
    return path.relative_to(base).as_posix() if base and path.is_relative_to(base) else path.name


def _derived_findings(root: Path, spec: ProductSpec, outputs: dict[str, Path], inputs: dict[str, Path | None]) -> list[Finding]:
    from harness.tools.shared.spec_runtime.render_check import render_consistency

    findings: list[Finding] = []
    for slot, meta in spec.outputs.items():
        if meta.get("role") != "derived" or slot not in outputs:
            continue
        try:
            findings.extend(render_consistency(root, spec, slot, {**inputs, **outputs}))
        except Exception as exc:  # noqa: BLE001 — surface as a finding
            findings.append(Finding("render_invalid", "block", f"{slot}: {exc}"))
    return findings


def build_context(spec: ProductSpec, outputs: dict[str, Path], inputs: dict[str, Path | None], *,
                  workspace: Path | None, repo_root: Path | None) -> ProductCheckContext:
    repo = Path(repo_root) if repo_root else None
    return ProductCheckContext(
        outputs={slot: OutputReaders(root=path, slot=slot) for slot, path in outputs.items()},
        inputs={slot: (OutputReaders(root=path, slot=slot) if path is not None and path.exists() else None)
                for slot, path in inputs.items()},
        rev=rev_of(outputs),
        workspace=Path(workspace) if workspace else None,
        repo_root=repo,
        knowledge=(Path(workspace) / "input" / "knowledge") if workspace else None,
    )


def run_checks(root: Path, spec: ProductSpec, ctx: ProductCheckContext) -> list[Finding]:
    findings: list[Finding] = []
    for item in spec.checks:
        severity = item.get("severity", "block")
        try:
            fn = load_check(root / spec.path, item["entry"])
            ctx.params = dict(item.get("with") or {})
            got = fn(ctx) or []
        except Exception as exc:  # noqa: BLE001
            findings.append(Finding("check_crashed", "block", f"{item['entry']}: {type(exc).__name__}: {exc}"))
            continue
        for finding in got:
            if isinstance(finding, dict):
                finding = Finding(**finding)
            findings.append(replace(finding, severity=severity))
    for reader in ctx.outputs.values():
        findings.extend(reader.consume_mutations())
    return findings


def check_product(root: Path, spec: ProductSpec, *, outputs: dict[str, Path], inputs: dict[str, Path | None] | None = None,
                  workspace: Path | None = None, repo_root: Path | None = None, checks: bool = True) -> GateResult:
    """Schema + shape + derived consistency for every slot, then the package checks (when the shape passes)."""
    # Older offline callers passed all files in one map. Inputs never enter the output digest.
    inputs = dict(inputs or {})
    outputs = dict(outputs)
    for key in spec.inputs:
        if key in outputs:
            inputs.setdefault(key, outputs.pop(key))
    missing = [s for s in spec.required_slots() if s not in outputs]
    base = (Path(workspace) / "artifacts") if workspace else None
    findings = [Finding("slot_unbound", "block", f"产物槽位未绑定路径：{s}") for s in missing]
    for key, meta in spec.inputs.items():
        if not meta.get("optional") and (not inputs.get(key) or not inputs[key].exists()):
            findings.append(Finding("input_unbound", "block", f"缺少上游产物：{key}"))
    findings.extend(_schema_findings(root, spec, outputs, base))
    if not findings:
        findings.extend(_derived_findings(root, spec, outputs, inputs or {}))
    if checks and not findings:
        ctx = build_context(spec, outputs, dict(inputs or {}), workspace=workspace, repo_root=repo_root or root)
        findings.extend(run_checks(root, spec, ctx))
    blocks = sum(1 for f in findings if f.severity in ("block", None))
    return GateResult(block_count=blocks, items=findings, digest=outputs_digest(outputs, base))
