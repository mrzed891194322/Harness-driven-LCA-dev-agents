"""OAuth status labels must match the provider, not a hardcoded ChatGPT string."""

from __future__ import annotations

import json
import time
from pathlib import Path

from backend.services.credentials_service import credentials_status


def test_oauth_masked_label_is_provider_specific(tmp_path: Path) -> None:
    cred = tmp_path / ".local" / "credentials"
    cred.mkdir(parents=True)
    future = int(time.time() * 1000) + 60_000
    (cred / "pi-auth.json").write_text(
        json.dumps(
            {
                "openai": {
                    "type": "oauth",
                    "access": "tok",
                    "refresh": "ref",
                    "expires": future,
                },
                "xai": {
                    "type": "oauth",
                    "access": "tok",
                    "refresh": "ref",
                    "expires": future,
                },
            }
        )
        + "\n",
        encoding="utf-8",
    )
    status = credentials_status(tmp_path)
    assert status["openai"]["masked"] == "OAuth · ChatGPT / subscription"
    assert status["xai"]["masked"] == "OAuth · SuperGrok / X Premium"
    assert "ChatGPT" not in status["xai"]["masked"]


def test_openai_oauth_proxy_base_url_warns(tmp_path: Path) -> None:
    cred = tmp_path / ".local" / "credentials"
    cred.mkdir(parents=True)
    future = int(time.time() * 1000) + 60_000
    (cred / "pi-auth.json").write_text(
        json.dumps(
            {
                "openai": {
                    "type": "oauth",
                    "access": "tok",
                    "refresh": "ref",
                    "expires": future,
                    "scopes": ["chatgpt.tokens.use.direct"],
                }
            }
        )
        + "\n",
        encoding="utf-8",
    )
    (cred / "pi-models.json").write_text(
        json.dumps({"providers": {"openai": {"baseUrl": "https://api.apikl.ai/v1"}}})
        + "\n",
        encoding="utf-8",
    )
    status = credentials_status(tmp_path)
    assert status["openai"]["expired"] is False
    assert "api.apikl.ai" in str(status["openai"].get("warning") or "")


def test_set_base_url_rejected_while_oauth(tmp_path: Path) -> None:
    from backend.services.credentials_service import set_provider_base_url

    cred = tmp_path / ".local" / "credentials"
    cred.mkdir(parents=True)
    future = int(time.time() * 1000) + 60_000
    (cred / "pi-auth.json").write_text(
        json.dumps(
            {
                "openai": {
                    "type": "oauth",
                    "access": "tok",
                    "refresh": "ref",
                    "expires": future,
                }
            }
        )
        + "\n",
        encoding="utf-8",
    )
    try:
        set_provider_base_url(tmp_path, "openai", "https://api.apikl.ai/v1")
        raise AssertionError("expected ValueError")
    except ValueError as exc:
        assert "OAuth" in str(exc)


def test_oauth_with_refresh_is_not_hard_expired_when_access_is_stale(tmp_path: Path) -> None:
    cred = tmp_path / ".local" / "credentials"
    cred.mkdir(parents=True)
    (cred / "pi-auth.json").write_text(
        json.dumps(
            {
                "openai": {
                    "type": "oauth",
                    "access": "tok",
                    "refresh": "ref",
                    "expires": 1,
                }
            }
        )
        + "\n",
        encoding="utf-8",
    )
    status = credentials_status(tmp_path)
    assert status["openai"]["expired"] is False
    assert "expired" not in status["openai"]["masked"]


def test_oauth_without_refresh_is_expired_when_access_is_stale(tmp_path: Path) -> None:
    cred = tmp_path / ".local" / "credentials"
    cred.mkdir(parents=True)
    (cred / "pi-auth.json").write_text(
        json.dumps(
            {
                "openai": {
                    "type": "oauth",
                    "access": "tok",
                    "refresh": "",
                    "expires": 1,
                }
            }
        )
        + "\n",
        encoding="utf-8",
    )
    status = credentials_status(tmp_path)
    assert status["openai"]["expired"] is True
    assert "expired" in status["openai"]["masked"]
