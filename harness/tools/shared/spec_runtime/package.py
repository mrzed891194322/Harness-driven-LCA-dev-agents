"""Strict spec-package loading and validation (§3.1, §5.4 P2)."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import re
from pathlib import Path
from typing import Any

import jsonschema
import yaml

from backend.workflow import layout
from backend.workflow.config import ConfigError, Spec, Upstream

PACKAGE_FORMAT = "spec-package/v1"
_LEGACY_VERSION = "0.0.0-legacy"

_HASH_FILES_SKIP = frozenset({"tests", "__pycache__"})
_HASH_GLOB_SKIP_SUFFIX = (".pyc",)


def _read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _load_yaml_dict(path: Path) -> dict[str, Any]:
    try:
        data = yaml.safe_load(_read_text(path))
    except yaml.YAMLError as exc:
        raise ConfigError(f"{path}: invalid YAML: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError(f"{path}: top level must be a mapping")
    return data


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    return _sha256_bytes(path.read_bytes())


def _forbid_escape(rel: str, *, where: str) -> None:
    p = Path(rel)
    if p.is_absolute() or ".." in p.parts:
        raise ConfigError(f"{where}: path must stay under the repo root (no '..'): {rel!r}")


def _rel_pkg(pkg_dir: Path, member: str) -> Path:
    target = (pkg_dir / member).resolve()
    if not target.is_relative_to(pkg_dir.resolve()):
        raise ConfigError(f"{pkg_dir}: path escapes package directory: {member!r}")
    return target


def _package_content_body(pkg_dir: Path) -> tuple[tuple[str, bytes], ...]:
    """Sorted relative path → raw bytes; skip tests/, __pycache__, .pyc."""
    rows: list[tuple[str, bytes]] = []
    for path in sorted(pkg_dir.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(pkg_dir)
        if rel.parts and rel.parts[0] in _HASH_FILES_SKIP:
            continue
        if path.suffix in _HASH_GLOB_SKIP_SUFFIX:
            continue
        rows.append((rel.as_posix(), path.read_bytes()))
    return tuple(rows)


def _yaml_file_body(path: Path) -> bytes:
    return path.read_bytes()


def scan_spec_id_conflicts(root: Path, spec_roots: list[Path] | None = None) -> list[str]:
    """Same id, different content → error messages (direct byte comparison, no digest)."""
    roots = spec_roots or [root / d for d in layout.SPEC_SCAN_DIRS]
    by_id: dict[str, list[tuple[str, object]]] = {}
    errors: list[str] = []

    def register(stem: str, rel: str, body: object) -> None:
        by_id.setdefault(stem, []).append((rel, body))

    for base in roots:
        folder = root / base if not base.is_absolute() else base
        if not folder.is_dir():
            continue
        for path in sorted(folder.glob("*.yaml")):
            register(path.stem, path.relative_to(root).as_posix(), _yaml_file_body(path))
        for spec_yaml in sorted(folder.glob("*/spec.yaml")):
            pkg_dir = spec_yaml.parent
            register(pkg_dir.name, pkg_dir.relative_to(root).as_posix(), _package_content_body(pkg_dir))

    for spec_id, rows in by_id.items():
        bodies = {body for _, body in rows}
        if len(bodies) > 1:
            detail = ", ".join(rel for rel, _ in rows)
            errors.append(f"spec id {spec_id!r}: conflicting definitions: {detail}")
    return errors


def _validate_renderer(pkg_dir: Path, render: dict[str, Any]) -> None:
    for name, block in render.items():
        if not isinstance(block, dict):
            raise ConfigError(f"{pkg_dir}/spec.yaml: render.{name} must be a mapping")
        entry = block.get("entry")
        locked = block.get("sha256")
        if not entry or not isinstance(entry, str):
            raise ConfigError(f"{pkg_dir}/spec.yaml: render.{name} needs entry")
        mod_path, _, func = entry.partition(":")
        if not mod_path or not func:
            raise ConfigError(f"{pkg_dir}/spec.yaml: render.{name}.entry must be module:func")
        script = _rel_pkg(pkg_dir, mod_path.replace(":", "/") if ":" in mod_path and "/" not in mod_path else mod_path)
        if not script.is_file():
            script = _rel_pkg(pkg_dir, mod_path)
        if not script.is_file():
            raise ConfigError(f"{pkg_dir}: render script missing: {mod_path}")
        actual = _sha256_file(script)
        if not isinstance(locked, str) or not locked.strip():
            raise ConfigError(f"{pkg_dir}/spec.yaml: render.{name}.sha256 required")
        if actual != locked.strip().lower():
            raise ConfigError(
                f"{pkg_dir}/spec.yaml: render.{name} sha256 mismatch "
                f"(expected {locked}, got {actual})"
            )


def _validate_skeleton(pkg_dir: Path, schema_rel: str, skeleton_rel: str, *, where: str) -> None:
    schema_path = _rel_pkg(pkg_dir, schema_rel)
    skel_path = _rel_pkg(pkg_dir, skeleton_rel)
    if not schema_path.is_file():
        raise ConfigError(f"{where}: schema missing: {schema_rel}")
    if not skel_path.is_file():
        raise ConfigError(f"{where}: skeleton missing: {skeleton_rel}")
    try:
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
        skeleton = json.loads(skel_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ConfigError(f"{where}: invalid JSON: {exc}") from exc
    try:
        jsonschema.Draft202012Validator(schema).validate(skeleton)
    except jsonschema.ValidationError as exc:
        raise ConfigError(f"{where}: skeleton fails schema: {exc.message}") from exc


def _normalize_checks(raw: list[Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            raise ConfigError("checks[] entries must be mappings")
        entry = item.get("entry")
        if not entry:
            raise ConfigError("each check needs entry: checks/x.py:fn")
        normalized = dict(item)
        # PyYAML reads an unquoted YAML 'on' key as boolean True.
        if True in normalized:
            normalized["on"] = normalized.pop(True)
        out.append(normalized)
    return out


def _load_submit_schema(pkg_dir: Path, rel: str) -> dict[str, Any] | None:
    path = _rel_pkg(pkg_dir, rel)
    if not path.is_file():
        raise ConfigError(f"{pkg_dir}: submit template missing: {rel}")
    return json.loads(path.read_text(encoding="utf-8"))


def _primary_output_schema(pkg_dir: Path, delivery: dict[str, Any]) -> dict[str, Any] | None:
    form = delivery.get("form")
    if form == "workspace":
        outputs = delivery.get("outputs") or {}
        for slot, meta in outputs.items():
            if not isinstance(meta, dict):
                continue
            if meta.get("role") == "authority" and meta.get("schema"):
                path = _rel_pkg(pkg_dir, str(meta["schema"]))
                if path.is_file():
                    return json.loads(path.read_text(encoding="utf-8"))
    if form == "results":
        result = delivery.get("result") or {}
        if result.get("schema"):
            path = _rel_pkg(pkg_dir, str(result["schema"]))
            if path.is_file():
                return json.loads(path.read_text(encoding="utf-8"))
    return None


def _validate_manifest(pkg_dir: Path, data: dict[str, Any]) -> tuple[dict[str, Any], Path]:
    allowed_keys = {
        "id", "version", "format", "title", "delivery", "prompt", "usage", "prompt_status",
        "shared_rules", "on_enter", "submit", "checks", "render", "upstream",
    }
    unknown = set(data) - allowed_keys
    if unknown:
        raise ConfigError(f"{pkg_dir}/spec.yaml: unknown fields: {sorted(unknown)}")
    if data.get("format") != PACKAGE_FORMAT:
        raise ConfigError(f"{pkg_dir}/spec.yaml: format must be {PACKAGE_FORMAT!r}")
    spec_id = data.get("id")
    if not isinstance(spec_id, str) or not spec_id:
        raise ConfigError(f"{pkg_dir}/spec.yaml: id required")
    if spec_id != pkg_dir.name:
        raise ConfigError(f"{pkg_dir}: id {spec_id!r} must match directory name {pkg_dir.name!r}")
    delivery = data.get("delivery")
    if not isinstance(delivery, dict) or "form" not in delivery:
        raise ConfigError(f"{pkg_dir}/spec.yaml: delivery.form required")
    form = delivery["form"]
    from harness.tools.shared.spec_runtime.forms import DELIVERY_FORMS

    if form not in DELIVERY_FORMS:
        raise ConfigError(f"{pkg_dir}/spec.yaml: invalid delivery.form {form!r}")
    if form == "workspace" and not isinstance(delivery.get("outputs"), dict):
        raise ConfigError(f"{pkg_dir}/spec.yaml: delivery.outputs required for workspace")
    if form == "results" and not isinstance(delivery.get("result"), dict):
        raise ConfigError(f"{pkg_dir}/spec.yaml: delivery.result required for results")
    submit = data.get("submit")
    if not isinstance(submit, dict) or not submit.get("template") or not submit.get("route_field"):
        raise ConfigError(f"{pkg_dir}/spec.yaml: submit.template and submit.route_field required")
    _rel_pkg(pkg_dir, submit["template"])
    if form == "receipt":
        for key, outcome in (submit.get("outcomes") or {}).items():
            if not isinstance(outcome, dict) or not outcome.get("delivers"):
                continue
            if outcome.get("escape"):
                raise ConfigError(
                    f"{pkg_dir}/spec.yaml: escape outcome {key!r} cannot declare delivers (I5)"
                )
            raise ConfigError(
                f"{pkg_dir}/spec.yaml: receipt outcome {key!r} must not set delivers (I3)"
            )
    for rel in data.get("shared_rules") or []:
        if not isinstance(rel, str) or not rel.endswith(".yaml"):
            raise ConfigError(f"{pkg_dir}/spec.yaml: shared_rules entries must end with .yaml")
        _forbid_escape(rel, where=f"{pkg_dir}/spec.yaml shared_rules")
    spec_path = pkg_dir / "spec.yaml"
    return data, spec_path


def load_spec_package(root: Path, pkg_dir: Path) -> Spec:
    """Load a directory package into a runtime Spec (templates not rendered)."""
    spec_yaml = pkg_dir / "spec.yaml"
    if not spec_yaml.is_file():
        raise ConfigError(f"missing {spec_yaml}")
    data = _load_yaml_dict(spec_yaml)
    data, spec_path = _validate_manifest(pkg_dir, data)
    rel = pkg_dir.relative_to(root).as_posix()

    prompt_rel = str(data["prompt"])
    usage_rel = str(data.get("usage") or "")
    _rel_pkg(pkg_dir, prompt_rel)
    if usage_rel:
        _rel_pkg(pkg_dir, usage_rel)

    delivery = data["delivery"]
    form = delivery["form"]
    outputs = dict(delivery.get("outputs") or {})
    for slot, meta in outputs.items():
        if not isinstance(meta, dict):
            continue
        schema_rel = meta.get("schema")
        skel_rel = meta.get("skeleton")
        if schema_rel and skel_rel:
            _validate_skeleton(pkg_dir, str(schema_rel), str(skel_rel), where=f"{pkg_dir} outputs.{slot}")
    render = data.get("render") or {}
    if render:
        _validate_renderer(pkg_dir, render)

    shared_rules = [str(x) for x in (data.get("shared_rules") or [])]
    checks = _normalize_checks(data.get("checks") or [])
    if not checks:
        raise ConfigError(f"{pkg_dir}/spec.yaml: checks must be non-empty")

    prompt_template = _read_text(_rel_pkg(pkg_dir, prompt_rel))
    usage_template = ""
    if usage_rel:
        from backend.workflow.config import parse_usage_rules

        usage_path = _rel_pkg(pkg_dir, usage_rel)
        usage_template = _read_text(usage_path)
        parse_usage_rules(usage_template, spec_id=data["id"], source=usage_path)

    upstream_raw = data.get("upstream") or {}
    upstream = Upstream.model_validate(upstream_raw) if isinstance(upstream_raw, dict) else Upstream()
    schema_ = _primary_output_schema(pkg_dir, delivery)
    on_enter = data.get("on_enter") if isinstance(data.get("on_enter"), dict) else None
    return Spec(
        id=data["id"],
        path=rel,
        format="package",
        version=str(data.get("version") or ""),
        form=form,
        prompt="",
        prompt_template=prompt_template,
        usage_template=usage_template,
        prompt_status=data.get("prompt_status"),
        schema_=schema_,
        checks=checks,
        upstream=upstream,
        outputs=outputs,
        result=delivery.get("result"),
        submit=data.get("submit"),
        render=render,
        shared_rules=shared_rules,
        on_enter=on_enter,
    )


def is_package_dir(root: Path, spec_ref: Path) -> bool:
    """True when ``spec_ref`` is a package directory or its spec.yaml."""
    if spec_ref.is_file() and spec_ref.name == "spec.yaml":
        return True
    if spec_ref.is_dir() and (spec_ref / "spec.yaml").is_file():
        return True
    candidate = root / spec_ref
    if candidate.is_dir() and (candidate / "spec.yaml").is_file():
        return True
    return False


def resolve_package_dir(root: Path, spec_id: str) -> Path | None:
    rel = Path(spec_id)
    if rel.is_absolute() or ".." in rel.parts:
        raise ConfigError(f"spec {spec_id!r}: path must stay under the repo root")
    if spec_id.endswith(".yaml"):
        return None
    candidates = [root / spec_id, root / spec_id / "spec.yaml"]
    pkg = root / spec_id
    if pkg.is_dir() and (pkg / "spec.yaml").is_file():
        return pkg
    if not spec_id.endswith(".yaml"):
        yaml_stem = root / f"{spec_id}.yaml"
        if yaml_stem.is_file():
            return None
    for base in layout.spec_scan_dirs():
        pkg = root / base / spec_id
        if pkg.is_dir() and (pkg / "spec.yaml").is_file():
            return pkg
    return None