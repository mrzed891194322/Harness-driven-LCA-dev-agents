"""Cross-process endpoint ownership; HTTP timeouts do not cancel server work."""

from __future__ import annotations

import functools
import getpass
import hashlib
import json
import os
import secrets
import tempfile
import threading
import time
from collections.abc import Callable
from contextlib import contextmanager
from pathlib import Path
from typing import TypeVar, overload

import requests

from .connection import (
    build_endpoint,
    close_ipc_client,
    is_transport_error,
    probe_ipc,
    session_budget_sec,
)

_local = threading.local()


def remaining_budget():
    deadline = getattr(_local, "deadline", None)
    if deadline is None:
        return None
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise requests.Timeout(
            "IPC call deadline exhausted; no further request submitted"
        )
    return remaining


def endpoint_lock_root() -> Path:
    user = hashlib.sha256(getpass.getuser().encode()).hexdigest()[:16]
    return Path(
        os.getenv(
            "LCA_IPC_LOCK_ROOT", str(Path(tempfile.gettempdir()) / f"lca-ipc-{user}")
        )
    )


def endpoint_uncertain_marker(host: str, port: int) -> Path:
    endpoint = build_endpoint(host, port)
    key = hashlib.sha256(endpoint.encode()).hexdigest()
    return endpoint_lock_root() / f"{key}.uncertain"


def endpoint_is_uncertain(host: str, port: int) -> bool:
    return endpoint_uncertain_marker(host, port).is_file()


def prior_uncertain_marker(host: str, port: int) -> bool:
    """True when guard entry found an uncertain marker from a prior holder."""
    endpoint = build_endpoint(host, port)
    if endpoint not in getattr(_local, "held", set()):
        return False
    return bool(getattr(_local, "prior_uncertain_at_entry", False))


def endpoint_was_uncertain_at_entry(host: str, port: int) -> bool:
    return prior_uncertain_marker(host, port)


def _write_guard_marker(uncertain: Path, endpoint: str) -> str:
    token = secrets.token_hex(16)
    uncertain.write_text(
        json.dumps(
            {
                "pid": os.getpid(),
                "endpoint": endpoint,
                "token": token,
                "tid": threading.get_ident(),
                "operation": getattr(_local, "operation", None),
                "started_at": time.time(),
            }
        ),
        encoding="utf-8",
    )
    _local.guard_marker_token = token
    return token


# Disposal gets its own short window after the main budget; each request in
# it must use a read timeout that fits (connect + read + margin <= window).
CLEANUP_WINDOW_SEC = 10.0
CLEANUP_READ_SEC = 8.0
CLEANUP_MARGIN_SEC = 0.5


def cleanup_read_sec() -> float:
    from .timeout_policy import DEFAULT_CONNECT_SEC

    return max(
        0.5,
        min(
            CLEANUP_READ_SEC,
            CLEANUP_WINDOW_SEC - DEFAULT_CONNECT_SEC - CLEANUP_MARGIN_SEC,
        ),
    )


@contextmanager
def cleanup_budget():
    """Reserve a bounded disposal attempt after the main request budget expires.

    Besides the fresh deadline, cap the HTTP read timeout so requests are not
    refused locally for needing the default 120 s read inside a 10 s window.
    """
    from .timeout_policy import ipc_read_cap_scope, ipc_read_scope

    previous = getattr(_local, "deadline", None)
    if previous is not None:
        _local.deadline = time.monotonic() + CLEANUP_WINDOW_SEC
    read = cleanup_read_sec()
    try:
        with ipc_read_scope(read), ipc_read_cap_scope(read):
            yield
    finally:
        _local.deadline = previous


class EndpointBusy(RuntimeError):
    pass


def endpoint_lock_path(host: str, port: int) -> Path:
    endpoint = build_endpoint(host, port)
    key = hashlib.sha256(endpoint.encode()).hexdigest()
    return endpoint_lock_root() / f"{key}.lock"


def endpoint_lock_holder(host: str, port: int) -> dict | None:
    """Non-blocking probe: return holder info when another op owns the IPC lock.

    Returns ``None`` when the lock is free (or already held by this thread).
    The holder dict carries pid / operation / started_at read from the
    guard marker when available; it is advisory diagnostics only.
    """
    endpoint = build_endpoint(host, port)
    if endpoint in getattr(_local, "held", set()):
        return None
    path = endpoint_lock_path(host, port)
    if not path.exists():
        return None
    try:
        with file_lock(path, timeout=0.0):
            return None
    except EndpointBusy:
        pass
    except OSError:
        return None
    holder: dict = {}
    try:
        raw = json.loads(
            endpoint_uncertain_marker(host, port).read_text(encoding="utf-8")
        )
        if isinstance(raw, dict):
            holder = {
                key: raw.get(key)
                for key in ("pid", "operation", "started_at")
                if raw.get(key) is not None
            }
    except (OSError, ValueError):
        pass
    return holder


def _transport_failure(exc):
    while exc is not None:
        if is_transport_error(exc):
            return True
        exc = exc.__cause__ or exc.__context__
    return False


@contextmanager
def file_lock(path: Path, timeout: float = 5.0):
    """OS-owned locks survive neither process death nor descriptor closure."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as stream:
        stream.seek(0)
        if stream.read(1) == b"":
            stream.write(b"0")
            stream.flush()
        started = time.monotonic()
        while True:
            try:
                if os.name == "nt":
                    import msvcrt

                    stream.seek(0)
                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except (BlockingIOError, OSError):
                if time.monotonic() - started >= timeout:
                    raise EndpointBusy(
                        "endpoint busy: lock wait exceeded deadline"
                    ) from None
                time.sleep(0.05)
        try:
            yield
        finally:
            if os.name == "nt":
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


@contextmanager
def endpoint_guard(host: str, port: int, *, budget_sec: float | None = None):
    endpoint = build_endpoint(host, port)
    held = getattr(_local, "held", set())
    if endpoint in held:
        yield
        return
    root = endpoint_lock_root()
    key = hashlib.sha256(endpoint.encode()).hexdigest()
    uncertain = root / f"{key}.uncertain"
    waiting_at = time.monotonic()
    with file_lock(root / f"{key}.lock"):
        _local.lock_wait_ms = round((time.monotonic() - waiting_at) * 1000)
        _local.prior_uncertain_at_entry = uncertain.exists()
        if _local.prior_uncertain_at_entry:
            client = None
            try:
                client = probe_ipc(host, port)
            except Exception as exc:
                raise EndpointBusy(
                    "previous IPC operation is uncertain; bounded probe failed"
                ) from exc
            finally:
                close_ipc_client(client)
        # A process killed while holding the lock leaves this marker behind.
        _write_guard_marker(uncertain, endpoint)
        _local.held = held | {endpoint}
        deadline_sec = (
            budget_sec
            if budget_sec is not None
            else session_budget_sec(long_running=False)
        )
        _local.deadline = time.monotonic() + deadline_sec
        _local.long_running = bool(getattr(_local, "long_running", False))
        try:
            yield
        except BaseException as exc:
            if isinstance(exc, Exception) and not _transport_failure(exc):
                uncertain.unlink(missing_ok=True)
            if isinstance(exc, Exception) and _transport_failure(exc):
                mark_uncertain()
            raise
        else:
            if not getattr(_local, "uncertain", False):
                uncertain.unlink(missing_ok=True)
        finally:
            _local.held = held
            _local.uncertain = False
            _local.deadline = None
            _local.long_running = False
            _local.prior_uncertain_at_entry = False
            _local.guard_marker_token = None


def mark_uncertain():
    _local.uncertain = True


def _call(fn, long_running, host, port, *args, **kwargs):
    _local.long_running = long_running
    result = fn(host, port, *args, **kwargs)
    if isinstance(result, dict):
        result["lock_wait_ms"] = getattr(_local, "lock_wait_ms", 0)
    # Some existing domain services preserve failures in result dictionaries.
    text = json.dumps(result, default=str).lower()
    if any(
        word in text
        for word in ("timed out", "timeout", "connectionerror", "connection refused")
    ):
        if isinstance(result, dict) and (
            result.get("errors") or result.get("error") or result.get("ok") is False
        ):
            mark_uncertain()
    return result


_Operation = TypeVar("_Operation", bound=Callable)


@overload
def serialized_ipc[Op: Callable](
    function: Op, *, long_running: bool = False, operation: str | None = None
) -> Op: ...


@overload
def serialized_ipc(
    function: None = None, *, long_running: bool = False, operation: str | None = None
) -> Callable[[_Operation], _Operation]: ...


def serialized_ipc(
    function=None, *, long_running: bool = False, operation: str | None = None
) -> Callable:
    def decorate(fn):
        @functools.wraps(fn)
        def wrapped(host, port, *args, **kwargs):
            budget = session_budget_sec(long_running=long_running)
            previous_op = getattr(_local, "operation", None)
            _local.operation = previous_op or operation or getattr(fn, "__name__", None)
            try:
                with endpoint_guard(host, port, budget_sec=budget):
                    return _call(fn, long_running, host, port, *args, **kwargs)
            finally:
                _local.operation = previous_op

        return wrapped

    if function is not None:
        return decorate(function)
    return decorate
