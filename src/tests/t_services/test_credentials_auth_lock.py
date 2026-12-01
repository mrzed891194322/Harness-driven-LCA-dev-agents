"""credentials_service must share the proper-lockfile auth lock and write atomically."""

from __future__ import annotations

import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from backend.services.credentials_service import (
    AuthFileLockTimeout,
    _auth_lock_path,
    auth_file_lock,
    clear_provider_key,
    credentials_status,
    load_pi_auth,
    pi_auth_path,
    save_provider_key,
)


def _write_auth(root: Path, payload: dict) -> Path:
    cred = root / ".local" / "credentials"
    cred.mkdir(parents=True)
    path = cred / "pi-auth.json"
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    path.chmod(0o600)
    return path


def test_auth_lock_is_exclusive(tmp_path: Path) -> None:
    path = _write_auth(tmp_path, {})
    held = threading.Event()
    release = threading.Event()

    def _hold() -> None:
        with auth_file_lock(path, timeout_ms=2_000):
            held.set()
            assert release.wait(2)

    worker = threading.Thread(target=_hold, daemon=True)
    worker.start()
    assert held.wait(1)
    with pytest.raises(AuthFileLockTimeout):
        with auth_file_lock(path, timeout_ms=200):
            raise AssertionError("second locker should not acquire")
    release.set()
    worker.join(timeout=2)
    assert not worker.is_alive()
    with auth_file_lock(path, timeout_ms=1_000):
        pass
    assert not _auth_lock_path(path).exists()


def test_stale_lock_directory_is_cleared(tmp_path: Path) -> None:
    path = _write_auth(tmp_path, {})
    lock_path = _auth_lock_path(path)
    os.mkdir(lock_path)
    stale = time.time() - 60
    os.utime(lock_path, (stale, stale))
    save_provider_key(tmp_path, "openai", "sk-stale-lock-1234")
    assert not lock_path.exists()
    auth = load_pi_auth(tmp_path)
    assert auth["openai"]["key"] == "sk-stale-lock-1234"


def test_concurrent_saves_do_not_drop_other_providers(tmp_path: Path) -> None:
    _write_auth(
        tmp_path,
        {
            "anthropic": {"type": "api_key", "key": "sk-ant-keep-me-ok"},
        },
    )
    with ThreadPoolExecutor(max_workers=2) as pool:
        future_openai = pool.submit(save_provider_key, tmp_path, "openai", "sk-openai-aaaaaaa1")
        future_xai = pool.submit(save_provider_key, tmp_path, "xai", "xai-bbbbbbbbbbb2")
        future_openai.result(timeout=5)
        future_xai.result(timeout=5)

    auth = load_pi_auth(tmp_path)
    assert auth["anthropic"]["key"] == "sk-ant-keep-me-ok"
    assert auth["openai"]["key"] == "sk-openai-aaaaaaa1"
    assert auth["xai"]["key"] == "xai-bbbbbbbbbbb2"
    status = credentials_status(tmp_path)
    assert status["openai"]["type"] == "api_key"
    assert status["xai"]["type"] == "api_key"
    assert not _auth_lock_path(pi_auth_path(tmp_path)).exists()


def test_waiting_writer_re_reads_latest_disk_state(tmp_path: Path) -> None:
    """A writer blocked on the shared lock must not overwrite a concurrent update."""
    from backend.services.credentials_service import _atomic_write_auth, _read_auth_map

    path = _write_auth(
        tmp_path,
        {"anthropic": {"type": "api_key", "key": "sk-ant-keep-me-ok"}},
    )
    holding = threading.Event()
    done_update = threading.Event()

    def _hold_and_write_openai() -> None:
        with auth_file_lock(path, timeout_ms=2_000):
            holding.set()
            time.sleep(0.2)
            auth = _read_auth_map(path)
            auth["openai"] = {"type": "api_key", "key": "sk-openai-aaaaaaa1"}
            _atomic_write_auth(path, auth)
        done_update.set()

    worker = threading.Thread(target=_hold_and_write_openai, daemon=True)
    worker.start()
    assert holding.wait(1)
    # This save blocks until the holder releases, then must merge xai onto the
    # disk state that already contains openai + anthropic.
    save_provider_key(tmp_path, "xai", "xai-bbbbbbbbbbb2")
    assert done_update.wait(2)
    worker.join(timeout=2)
    auth = load_pi_auth(tmp_path)
    assert auth["anthropic"]["key"] == "sk-ant-keep-me-ok"
    assert auth["openai"]["key"] == "sk-openai-aaaaaaa1"
    assert auth["xai"]["key"] == "xai-bbbbbbbbbbb2"


def test_clear_provider_keeps_other_providers(tmp_path: Path) -> None:
    save_provider_key(tmp_path, "openai", "sk-openai-to-clear1")
    save_provider_key(tmp_path, "xai", "xai-should-remain-2")
    clear_provider_key(tmp_path, "openai")
    auth = load_pi_auth(tmp_path)
    assert "openai" not in auth
    assert auth["xai"]["key"] == "xai-should-remain-2"


def test_save_writes_mode_0600_and_lock_uses_realpath(tmp_path: Path) -> None:
    path = pi_auth_path(tmp_path)
    save_provider_key(tmp_path, "openai", "sk-mode-check-1234")
    assert (path.stat().st_mode & 0o777) == 0o600
    # A symlink alias must share the same lock path as the canonical file.
    alias = path.parent / "auth-alias.json"
    alias.symlink_to(path)
    assert _auth_lock_path(alias) == _auth_lock_path(path)
