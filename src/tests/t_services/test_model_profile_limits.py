"""Optional per-profile max_tokens / context_window reach the launch model profile."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from backend.core.runtime.model_profiles import resolve_model_profile, upsert_local_profile


def _write(root: Path, profiles: dict) -> None:
    path = root / ".local" / "model_profiles.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(profiles), encoding="utf-8")


def test_profile_limits_are_forwarded_in_parameters(tmp_path: Path) -> None:
    _write(
        tmp_path,
        {
            "LM-Studio-spark-x2.6-4b": {
                "display_name": "Spark",
                "provider": "LM Studio",
                "model_id": "spark-x2.6-4b",
                "api_type": "openai-completions",
                "base_url": "http://127.0.0.1:1234/v1",
                "max_tokens": 65536,
                "context_window": 128000,
            }
        },
    )
    profile = resolve_model_profile("LM-Studio-spark-x2.6-4b", project_root=tmp_path)
    assert profile.parameters["max_tokens"] == 65536
    assert profile.parameters["context_window"] == 128000
    # Launch spec only allows known top-level profile fields.
    assert "max_tokens" not in profile.to_dict()
    assert profile.to_dict()["parameters"]["max_tokens"] == 65536


def test_profile_without_limits_keeps_parameters_unchanged(tmp_path: Path) -> None:
    _write(
        tmp_path,
        {
            "plain": {
                "provider": "LM Studio",
                "model_id": "spark-x2.6-4b",
                "api_type": "openai-completions",
                "base_url": "http://127.0.0.1:1234/v1",
                "max_tokens": 0,
                "context_window": "128000",
            }
        },
    )
    profile = resolve_model_profile("plain", project_root=tmp_path)
    assert profile.parameters == {}


def test_upsert_preserves_existing_limits(tmp_path: Path) -> None:
    _write(
        tmp_path,
        {
            "spark": {
                "provider": "LM Studio",
                "model_id": "spark-x2.6-4b",
                "api_type": "openai-completions",
                "base_url": "http://127.0.0.1:1234/v1",
                "max_tokens": 65536,
                "context_window": 128000,
            }
        },
    )
    entry = upsert_local_profile(
        tmp_path,
        "spark",
        {
            "display_name": "Spark renamed",
            "provider": "LM Studio",
            "model_id": "spark-x2.6-4b",
            "api_type": "openai-completions",
            "base_url": "http://127.0.0.1:1234/v1",
        },
    )
    assert entry["max_tokens"] == 65536
    assert entry["context_window"] == 128000
    saved = json.loads((tmp_path / ".local" / "model_profiles.json").read_text())
    assert saved["spark"]["max_tokens"] == 65536


SPARK = {
    "display_name": "Spark-X2.6-4B (LM Studio)",
    "provider": "LM Studio",
    "model_id": "spark-x2.6-4b",
    "api_type": "openai-completions",
    "base_url": "http://127.0.0.1:1234/v1",
    "max_tokens": 65536,
    "context_window": 128000,
}

NEMOTRON = {
    "display_name": "Nemotron-3.5-Bolt-E4B (LM Studio)",
    "provider": "LM Studio",
    "model_id": "nvidia-nemotron-3.5-bolt-e4b-4gb",
    "api_type": "openai-completions",
    "base_url": "http://127.0.0.1:1234/v1",
    "max_tokens": 32768,
    "context_window": 65536,
}


@pytest.mark.parametrize("key", ["LM Studio/spark-x2.6-4b", "LM-Studio-spark-x2.6-4b"])
def test_independent_root_resolves_both_profile_key_styles(tmp_path: Path, key: str) -> None:
    main = tmp_path / "main"
    clone = tmp_path / "independent-clone"
    _write(main, {key: {**SPARK, "max_tokens": 1024, "context_window": 2048}})
    _write(clone, {key: SPARK, "LM-Studio-nvidia-nemotron-3.5-bolt-e4b-4gb": NEMOTRON})

    for ref in (key, "LM Studio/spark-x2.6-4b"):
        profile = resolve_model_profile(ref, project_root=clone)
        assert profile.profile_id == ref
        assert profile.provider == "LM Studio"
        assert profile.model_id == "spark-x2.6-4b"
        assert profile.display_name == SPARK["display_name"]
        assert profile.api_type == "openai-completions"
        assert profile.base_url == "http://127.0.0.1:1234/v1"
        assert profile.to_dict()["parameters"] == {"max_tokens": 65536, "context_window": 128000}

    nemotron = resolve_model_profile(
        "LM Studio/nvidia-nemotron-3.5-bolt-e4b-4gb", project_root=clone
    )
    assert nemotron.provider == "LM Studio"
    assert nemotron.model_id == NEMOTRON["model_id"]
    assert nemotron.api_type == "openai-completions"
    assert nemotron.base_url == "http://127.0.0.1:1234/v1"
    assert nemotron.parameters == {"max_tokens": 32768, "context_window": 65536}

    other = resolve_model_profile("LM Studio/spark-x2.6-4b", project_root=main)
    assert other.parameters == {"max_tokens": 1024, "context_window": 2048}


def test_provider_model_fallback_is_scoped_and_exact_id_wins(tmp_path: Path) -> None:
    nested = {
        **SPARK,
        "provider": "Nvidia",
        "model_id": "nvidia/nemotron-3.5-super-vl-120b-a12b",
        "base_url": "https://example.invalid/v1",
    }
    _write(
        tmp_path,
        {
            "spark": SPARK,
            "nested": nested,
            "explicit": {**SPARK, "max_tokens": 4096},
            "LM Studio/alias": {**SPARK, "max_tokens": 8192},
        },
    )
    found = resolve_model_profile(
        "Nvidia/nvidia/nemotron-3.5-super-vl-120b-a12b", project_root=tmp_path
    )
    assert found.provider == "Nvidia"
    assert found.model_id == nested["model_id"]
    assert found.base_url == "https://example.invalid/v1"

    assert resolve_model_profile("explicit", project_root=tmp_path).parameters["max_tokens"] == 4096
    # The first configured match is used deterministically.
    assert resolve_model_profile("LM Studio/spark-x2.6-4b", project_root=tmp_path).parameters["max_tokens"] == 65536

    _write(
        tmp_path,
        {
            "spark": SPARK,
            "LM Studio/spark-x2.6-4b": {**SPARK, "max_tokens": 8192},
        },
    )
    exact = resolve_model_profile("LM Studio/spark-x2.6-4b", project_root=tmp_path)
    assert exact.parameters["max_tokens"] == 8192

    for ref in ("Other/spark-x2.6-4b", "LM Studio/unknown", "spark-x2.6-4b"):
        unknown = resolve_model_profile(ref, project_root=tmp_path)
        assert unknown.parameters == {}
        assert unknown.api_type == ""
        assert unknown.base_url == ""
