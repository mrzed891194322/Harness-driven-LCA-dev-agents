"""离线护栏：禁止连真实 openLCA 端口与用户 pi-runtime 套接字。"""
from __future__ import annotations

import os
import socket
from pathlib import Path

import pytest

from tests.conftest import PROJECT_ROOT, _FORBIDDEN_PORTS


def test_forbidden_tcp_ports_include_stacks():
    assert 8080 in _FORBIDDEN_PORTS
    assert 8810 in _FORBIDDEN_PORTS
    assert 3010 in _FORBIDDEN_PORTS


def test_connecting_forbidden_port_raises():
    for port in (8080, 8810, 3010):
        if port not in _FORBIDDEN_PORTS:
            pytest.skip(f"port {port} not in guard list")
        with pytest.raises(RuntimeError, match="tests must not connect"):
            socket.create_connection(("127.0.0.1", port), timeout=0.01)


def test_connecting_local_run_socket_raises(tmp_path: Path):
    sock_path = PROJECT_ROOT / ".local" / "run" / "test-guard.sock"
    sock_path.parent.mkdir(parents=True, exist_ok=True)
    if not sock_path.exists():
        try:
            server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            server.bind(str(sock_path))
            server.listen(1)
        except OSError:
            pytest.skip("cannot bind unix socket in .local/run")
        finally:
            try:
                server.close()
            except Exception:
                pass
    with pytest.raises(RuntimeError, match="tests must not connect"):
        socket.socket(socket.AF_UNIX, socket.SOCK_STREAM).connect(str(sock_path))


def test_openlca_ipc_port_forced_offline():
    assert os.environ.get("OPENLCA_IPC_PORT") == "1"