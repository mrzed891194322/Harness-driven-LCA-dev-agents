"""Project model profiles (non-secret).

Shipped defaults in src/backend/core/runtime/model_profiles.json stay empty so a
fresh checkout has no models until the user configures them. User profiles and
custom endpoints live in .local/model_profiles.json (merged on top).
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from backend.core.contracts.session_launch_spec import ModelProfile
from backend.core.agents.catalog import split_pi_model_ref

DEFAULT_PROFILES_PATH = Path("src/backend/core/runtime/model_profiles.json")
LOCAL_PROFILES_PATH = Path(".local/model_profiles.json")

_PROFILE_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$")
# Optional profile limits forwarded to Pi models.json (Pi defaults: 16384 / 128000).
_LIMIT_KEYS = ("max_tokens", "context_window")


def _positive_int(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        return None
    return value


def _profiles_path(project_root: Path) -> Path:
    return project_root / DEFAULT_PROFILES_PATH


def _local_profiles_path(project_root: Path) -> Path:
    return project_root / LOCAL_PROFILES_PATH


def _read_json_map(path: Path) -> dict[str, dict[str, Any]]:
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(raw, dict):
        return {}
    out: dict[str, dict[str, Any]] = {}
    for key, value in raw.items():
        if isinstance(value, dict):
            out[str(key)] = value
    return out


def load_profiles(project_root: Path) -> dict[str, dict[str, Any]]:
    base = _read_json_map(_profiles_path(project_root))
    local = _read_json_map(_local_profiles_path(project_root))
    merged = dict(base)
    merged.update(local)
    return merged


def allocate_profile_id(
    project_root: Path,
    provider: str,
    model_id: str,
    *,
    preferred: str = "",
    keep: str = "",
) -> str:
    """Use an explicit id, else keep the profile being edited, else slug provider and model."""
    chosen = (preferred or "").strip()
    if chosen:
        if not _PROFILE_ID_RE.match(chosen):
            raise ValueError("profile_id 须为字母数字开头，可含 ._-，最长 64")
        return chosen
    kept = (keep or "").strip()
    if kept and _PROFILE_ID_RE.match(kept):
        return kept
    provider_slug = _slug_piece(provider) or "model"
    model_slug = _slug_piece(model_id) or "custom"
    base = f"{provider_slug}-{model_slug}"
    if not base[0].isalnum():
        base = f"m{base}"
    base = base[:64].strip("-._") or "model"
    taken = set(load_profiles(project_root))
    if kept:
        taken.discard(kept)
    candidate = base
    suffix_n = 2
    while candidate in taken:
        suffix = f"-{suffix_n}"
        candidate = f"{base[: 64 - len(suffix)].strip('-._')}{suffix}"
        suffix_n += 1
        if suffix_n > 1000:
            raise ValueError("无法分配端点 id")
    return candidate


def _slug_piece(value: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9._-]+", "-", (value or "").strip())
    cleaned = re.sub(r"-{2,}", "-", cleaned).strip("-._")
    return cleaned


def upsert_local_profile(
    project_root: Path,
    profile_id: str,
    profile: dict[str, Any],
) -> dict[str, Any]:
    pid = (profile_id or "").strip()
    if not pid or not _PROFILE_ID_RE.match(pid):
        raise ValueError("profile_id 须为字母数字开头，可含 ._-，最长 64")
    provider = str(profile.get("provider") or "").strip()
    model_id = str(profile.get("model_id") or "").strip()
    if not provider or not model_id:
        raise ValueError("provider 与 model_id 必填")
    entry: dict[str, Any] = {
        "display_name": str(profile.get("display_name") or pid).strip() or pid,
        "provider": provider,
        "model_id": model_id,
    }
    api_type = str(profile.get("api_type") or "").strip()
    base_url = str(profile.get("base_url") or "").strip()
    if api_type:
        entry["api_type"] = api_type
    if base_url:
        entry["base_url"] = base_url
    path = _local_profiles_path(project_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    local = _read_json_map(path)
    # Optional per-profile output/context limits survive a settings-page re-save
    # unless the caller supplies them explicitly.
    previous = local.get(pid) or {}
    for key in _LIMIT_KEYS:
        value = profile[key] if key in profile else previous.get(key)
        limit = _positive_int(value)
        if limit is not None:
            entry[key] = limit
    local[pid] = entry
    path.write_text(json.dumps(local, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return entry


def delete_local_profile(project_root: Path, profile_id: str) -> None:
    """Remove one local profile entry."""
    pid = (profile_id or "").strip()
    if not pid:
        return
    path = _local_profiles_path(project_root)
    local = _read_json_map(path)
    if pid not in local:
        return
    del local[pid]
    if local:
        path.write_text(json.dumps(local, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    elif path.is_file():
        path.unlink()


def resolve_model_profile(model_ref: str, *, project_root: Path) -> ModelProfile:
    profiles = load_profiles(project_root)
    default = profiles.get("default") or {}
    matched = model_ref if model_ref in profiles else None
    if matched is None:
        # Exact profile ids take precedence; otherwise accept provider/model_id.
        ref_provider, ref_model = split_pi_model_ref(model_ref)
        if ref_provider and ref_model:
            for pid, candidate in profiles.items():
                if (
                    str(candidate.get("provider") or "").strip() == ref_provider
                    and str(candidate.get("model_id") or "").strip() == ref_model
                ):
                    matched = pid
                    break
    if matched is not None:
        raw = profiles[matched]
        parameters = dict(raw.get("parameters") or {})
        # Launch spec forbids extra top-level profile fields, so optional limits
        # travel in parameters (max_tokens / context_window) to pi-runtime.
        for key in _LIMIT_KEYS:
            limit = _positive_int(raw.get(key))
            if limit is not None:
                parameters[key] = limit
        return ModelProfile(
            profile_id=model_ref,
            provider=str(raw.get("provider") or ""),
            model_id=str(raw.get("model_id") or ""),
            display_name=str(raw.get("display_name") or model_ref),
            api_type=str(raw.get("api_type") or ""),
            base_url=str(raw.get("base_url") or ""),
            parameters=parameters,
        )
    provider, model_id = split_pi_model_ref(model_ref)
    # Optional user-defined profile id "default" may fill blanks; never invent a vendor.
    if not provider and default:
        provider = str(default.get("provider") or "")
    if not model_id and default:
        model_id = str(default.get("model_id") or "")
    if not model_id:
        model_id = model_ref
    return ModelProfile(
        profile_id=model_ref,
        provider=provider,
        model_id=model_id,
        display_name=model_ref,
    )
