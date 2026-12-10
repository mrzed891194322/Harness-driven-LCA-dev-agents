"""Strict spec-package loading (harness-arch-v6 §5.1, §7.1): ``kind: product`` and the one ``kind: message``."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from dataclasses import dataclass, field
from typing import Any

import jsonschema
import yaml

from backend.workflow import layout
from backend.workflow.errors import ConfigError

PACKAGE_FORMAT = "spec-package/v2"
KINDS = ("product", "message")
MESSAGE_SPEC_ID = "message"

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
        if True in normalized or "on" in normalized or "when" in normalized:
            raise ConfigError("checks[] must not declare 'on' / 'when' (product specs are outcome-neutral, I8)")
        unknown = set(normalized) - {"entry", "severity", "with", "id"}
        if unknown:
            raise ConfigError(f"checks[] unknown fields: {sorted(unknown)}")
        if normalized.get("severity", "block") not in ("block", "warn"):
            raise ConfigError(f"checks[] invalid severity {normalized.get('severity')!r}")
        out.append(normalized)
    return out



@dataclass
class ProductSpec:
    """A loaded ``kind: product`` package (harness-arch-v6 §7.1)."""

    id: str
    path: str  # repo-root-relative package dir
    version: str
    title: str = ""
    prompt_template: str = ""
    outputs: dict[str, dict] = field(default_factory=dict)
    inputs: dict[str, dict] = field(default_factory=dict)
    checks: list[dict] = field(default_factory=list)
    render: dict[str, dict] = field(default_factory=dict)
    shared_rules: list[str] = field(default_factory=list)
    schema_: dict | None = None  # primary authority schema
    kind: str = "product"
    format: str = PACKAGE_FORMAT

    def required_slots(self) -> list[str]:
        return [slot for slot, meta in self.outputs.items() if not meta.get("optional")]


@dataclass
class MessageSpec:
    """The one ``kind: message`` package (harness-arch-v6 §5)."""

    id: str
    path: str
    version: str
    prompt_template: str
    schema: dict
    intents: dict[str, dict]
    checks: list[dict]
    prompts: dict[str, str]  # orchestrator / subagent / reviewer
    kind: str = "message"
    format: str = PACKAGE_FORMAT


_PRODUCT_KEYS = {"id", "kind", "version", "format", "title", "prompt", "outputs", "inputs", "render",
                 "checks", "shared_rules"}
_MESSAGE_KEYS = {"id", "kind", "version", "format", "title", "prompt", "schema", "intents", "checks"}
_OUTPUT_KEYS = {"role", "schema", "skeleton", "derived_from", "render", "nonempty", "json_parseable", "frozen",
                "optional"}
_ROLES = {"authority", "derived", "dir"}
_INPUT_KEYS = {"spec", "slot", "optional"}
PROMPT_ROLES = ("orchestrator", "subagent", "reviewer")


def _common(pkg_dir: Path, data: dict[str, Any], allowed: set[str], kind: str) -> None:
    where = f"{pkg_dir}/spec.yaml"
    unknown = set(data) - allowed
    if unknown:
        raise ConfigError(f"{where}: unknown fields: {sorted(unknown)}")
    if data.get("format") != PACKAGE_FORMAT:
        raise ConfigError(f"{where}: format must be {PACKAGE_FORMAT!r}")
    if data.get("kind") != kind:
        raise ConfigError(f"{where}: kind must be {kind!r}")
    spec_id = data.get("id")
    if not isinstance(spec_id, str) or not spec_id:
        raise ConfigError(f"{where}: id required")
    if spec_id != pkg_dir.name:
        raise ConfigError(f"{pkg_dir}: id {spec_id!r} must match directory name {pkg_dir.name!r}")
    if not isinstance(data.get("version"), str) or not data["version"]:
        raise ConfigError(f"{where}: version required")
    if not isinstance(data.get("prompt"), str) or not _rel_pkg(pkg_dir, data["prompt"]).is_file():
        raise ConfigError(f"{where}: prompt file required")


def _primary_schema(pkg_dir: Path, outputs: dict[str, dict]) -> dict | None:
    for meta in outputs.values():
        if meta.get("role") == "authority" and meta.get("schema"):
            return json.loads(_rel_pkg(pkg_dir, str(meta["schema"])).read_text(encoding="utf-8"))
    return None


def spec_kind(pkg_dir: Path) -> str | None:
    try:
        data = _load_yaml_dict(pkg_dir / "spec.yaml")
    except ConfigError:
        return None
    kind = data.get("kind")
    return kind if kind in KINDS else None


def load_product_package(root: Path, pkg_dir: Path) -> ProductSpec:
    spec_yaml = pkg_dir / "spec.yaml"
    if not spec_yaml.is_file():
        raise ConfigError(f"missing {spec_yaml}")
    data = _load_yaml_dict(spec_yaml)
    _common(pkg_dir, data, _PRODUCT_KEYS, "product")
    where = f"{spec_yaml}"
    outputs = data.get("outputs")
    if not isinstance(outputs, dict) or not outputs:
        raise ConfigError(f"{where}: outputs must be a non-empty mapping")
    for slot, meta in outputs.items():
        if not isinstance(meta, dict):
            raise ConfigError(f"{where}: outputs.{slot} must be a mapping")
        unknown = set(meta) - _OUTPUT_KEYS
        if unknown:
            raise ConfigError(f"{where}: outputs.{slot} unknown fields: {sorted(unknown)}")
        if meta.get("role") not in _ROLES:
            raise ConfigError(f"{where}: outputs.{slot}.role must be one of {sorted(_ROLES)}")
        if meta.get("schema") and not _rel_pkg(pkg_dir, str(meta["schema"])).is_file():
            raise ConfigError(f"{where}: outputs.{slot}.schema missing: {meta['schema']}")
        if meta.get("schema") and meta.get("skeleton"):
            _validate_skeleton(pkg_dir, str(meta["schema"]), str(meta["skeleton"]), where=f"{pkg_dir} outputs.{slot}")
        elif meta.get("skeleton") and not _rel_pkg(pkg_dir, str(meta["skeleton"])).is_file():
            raise ConfigError(f"{where}: outputs.{slot}.skeleton missing: {meta['skeleton']}")
        if meta.get("role") == "derived":
            if meta.get("render") not in (data.get("render") or {}):
                raise ConfigError(f"{where}: outputs.{slot} derived slot needs a declared render")
    inputs = data.get("inputs") or {}
    if not isinstance(inputs, dict):
        raise ConfigError(f"{where}: inputs must be a mapping")
    for slot, meta in inputs.items():
        if slot in outputs:
            raise ConfigError(f"{where}: inputs.{slot} collides with an output slot")
        if not isinstance(meta, dict) or set(meta) - _INPUT_KEYS or not meta.get("spec") or not meta.get("slot"):
            raise ConfigError(f"{where}: inputs.{slot} must be {{spec, slot, optional?}}")
    render = data.get("render") or {}
    if render:
        _validate_renderer(pkg_dir, render)
    checks = _normalize_checks(data.get("checks") or [])
    if not checks:
        raise ConfigError(f"{where}: checks must be non-empty")
    for item in checks:
        _check_module(pkg_dir, item["entry"])
    shared_rules = [str(x) for x in (data.get("shared_rules") or [])]
    for rel in shared_rules:
        if not rel.endswith(".yaml"):
            raise ConfigError(f"{where}: shared_rules entries must end with .yaml")
        _forbid_escape(rel, where=f"{where} shared_rules")
    return ProductSpec(
        id=data["id"],
        path=pkg_dir.relative_to(root).as_posix() if pkg_dir.is_relative_to(root) else str(pkg_dir),
        version=str(data["version"]),
        title=str(data.get("title") or ""),
        prompt_template=_read_text(_rel_pkg(pkg_dir, data["prompt"])),
        outputs={k: dict(v) for k, v in outputs.items()},
        inputs={k: dict(v) for k, v in inputs.items()},
        checks=checks,
        render=dict(render),
        shared_rules=shared_rules,
        schema_=_primary_schema(pkg_dir, outputs),
    )


def _check_module(pkg_dir: Path, entry: str) -> Path:
    mod_path, _, attr = str(entry).partition(":")
    if not mod_path or not attr:
        raise ConfigError(f"{pkg_dir}: bad check entry {entry!r}")
    path = _rel_pkg(pkg_dir, mod_path)
    if not path.is_relative_to((pkg_dir / "checks").resolve()) or path.suffix != ".py" or not path.is_file():
        raise ConfigError(f"{pkg_dir}: check must be a Python module under checks/: {entry!r}")
    return path


def load_message_package(root: Path, pkg_dir: Path | None = None) -> MessageSpec:
    pkg_dir = pkg_dir or (root / layout.MESSAGE_SPEC)
    spec_yaml = pkg_dir / "spec.yaml"
    if not spec_yaml.is_file():
        raise ConfigError(f"missing {spec_yaml}")
    data = _load_yaml_dict(spec_yaml)
    _common(pkg_dir, data, _MESSAGE_KEYS, "message")
    where = str(spec_yaml)
    schema_path = _rel_pkg(pkg_dir, str(data.get("schema") or ""))
    if not data.get("schema") or not schema_path.is_file():
        raise ConfigError(f"{where}: schema file required")
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator.check_schema(schema)
    intents = data.get("intents")
    if not isinstance(intents, dict) or not intents:
        raise ConfigError(f"{where}: intents required")
    for name, meta in intents.items():
        if not isinstance(meta, dict) or set(meta) - {"from", "requires"}:
            raise ConfigError(f"{where}: intents.{name} must be {{from, requires?}}")
        frm = meta.get("from")
        roles = [frm] if isinstance(frm, str) else frm
        from backend.workflow.config import KINDS  # closed set owner (lazy: config imports this module)

        if not roles or any(r not in KINDS for r in roles):
            raise ConfigError(f"{where}: intents.{name}.from must name orchestrator/worker/reviewer")
        meta["from"] = list(roles)
        meta["requires"] = list(meta.get("requires") or [])
    checks = _normalize_checks(data.get("checks") or [])
    for item in checks:
        _check_module(pkg_dir, item["entry"])
    prompts = {}
    for role in PROMPT_ROLES:
        path = pkg_dir / "prompts" / f"{role}.md"
        if not path.is_file():
            raise ConfigError(f"{pkg_dir}: missing prompts/{role}.md")
        prompts[role] = _read_text(path)
    return MessageSpec(
        id=data["id"],
        path=pkg_dir.relative_to(root).as_posix() if pkg_dir.is_relative_to(root) else str(pkg_dir),
        version=str(data["version"]),
        prompt_template=_read_text(_rel_pkg(pkg_dir, data["prompt"])),
        schema=schema,
        intents=intents,
        checks=checks,
        prompts=prompts,
    )


def resolve_package_dir(root: Path, spec_id: str) -> Path:
    """Product spec id → its package dir in the configured spec roots (no paths, no legacy files)."""
    if not isinstance(spec_id, str) or not spec_id or Path(spec_id).name != spec_id or spec_id in (".", ".."):
        raise ConfigError(f"invalid spec id: {spec_id!r}")
    matches = [root / base / spec_id for base in layout.spec_scan_dirs()
               if (root / base / spec_id / "spec.yaml").is_file()]
    if len(matches) != 1:
        raise ConfigError(f"spec {spec_id!r}: expected one package under {[str(b) for b in layout.spec_scan_dirs()]}, "
                          f"found {len(matches)}")
    return matches[0]


def load_spec_package(root: Path, pkg_dir: Path) -> ProductSpec:
    return load_product_package(root, pkg_dir)


def load_product_spec(root: Path, spec_id: str) -> ProductSpec:
    if spec_id == MESSAGE_SPEC_ID:
        raise ConfigError("spec 'message' is the communication spec, not a product spec")
    return load_product_package(root, resolve_package_dir(root, spec_id))


def package_hash(pkg_dir: Path) -> str:
    """Hash of the package content (tests/ excluded); used for tool-schema drift detection."""
    digest = hashlib.sha256()
    for rel, body in _package_content_body(pkg_dir):
        digest.update(rel.encode() + b"\0" + body + b"\0")
    return digest.hexdigest()
