"""OAuth status labels must match the provider, not a hardcoded ChatGPT string."""

from __future__ import annotations

import json
from pathlib import Path

from backend.services.credentials_service import credentials_status


def test_oauth_masked_label_is_provider_specific(tmp_path: Path) -> None:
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
                },
                "xai": {
                    "type": "oauth",
                    "access": "tok",
                    "refresh": "ref",
                    "expires": 1,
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
