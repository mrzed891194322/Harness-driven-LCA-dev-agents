"""离线护栏：禁止连真实 openLCA 端口与用户 pi-runtime 套接字。"""
from __future__ import annotations

import os
import socket
from unittest.mock import Mock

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


def test_connecting_local_run_socket_raises():
    sock_path = PROJECT_ROOT / ".local" / "run" / "test-guard.sock"
    # The guard stops connect before the OS attempts to reach this name.
    # Binding a server here leaks a socket and can fail on long build paths.
    with pytest.raises(RuntimeError, match="tests must not connect"):
        socket.socket.connect(Mock(spec=socket.socket), str(sock_path))


def test_openlca_ipc_port_forced_offline():
    assert os.environ.get("OPENLCA_IPC_PORT") == "1"
