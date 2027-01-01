from __future__ import annotations

import os
import sys
import time
from collections.abc import Callable
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Literal

import olca_ipc
import olca_schema
import requests
from requests.adapters import HTTPAdapter

type TimeoutValue = float | tuple[float, float]
type IpcToolProfile = Literal["none", "health", "short", "long"]

DEFAULT_SHORT_SESSION_BUDGET_SEC = 270.0
DEFAULT_LONG_SESSION_BUDGET_SEC = 7200.0
DEFAULT_READ_SEC = 30.0
DEFAULT_LONG_READ_SEC = 600.0
MCP_TIMEOUT_BUFFER_SEC = 120.0
IPC_TOOL_TIMEOUT_MIN_SEC = 300.0
IPC_TOOL_TIMEOUT_MAX_SEC = 7200.0

IPC_TOOL_PROFILES: dict[str, IpcToolProfile] = {
    "get_import_operation": "none",
    "health_check": "health",
    "query_descriptors": "long",
    "query_descriptors_batch": "long",
    "get_process_details": "long",
    "inspect_provider": "long",
    "get_flow_providers": "long",
    "validate_providers_batch": "long",
    "preflight_import_lci": "long",
    "import_lci": "long",
    "get_model_graph": "long",
    "inspect_system": "long",
    "solve_system": "long",
    "create_system": "long",
    "read_system_result": "none",
    "calculate_product_system": "long",
    "cleanup_output": "long",
}

_ipc_budget_override: ContextVar[float | None] = ContextVar(
    "ipc_budget_override", default=None
)

HEALTH_REQUEST_TIMEOUT: TimeoutValue = (1.0, 3.0)
HEALTH_RECONNECTS = 3
HEALTH_BACKOFF_SECONDS = (0.25, 0.5, 1.0)


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        return default
    return value if value > 0 else default


def read_sec() -> float:
    return _env_float("OPENLCA_IPC_READ_SEC", DEFAULT_READ_SEC)


def long_read_sec() -> float:
    return _env_float("OPENLCA_IPC_LONG_READ_SEC", DEFAULT_LONG_READ_SEC)


def session_budget_sec(*, long_running: bool = False) -> float:
    override = _ipc_budget_override.get()
    if long_running and override is not None:
        return max(override, long_read_sec() + 1.0)
    if long_running:
        budget = _env_float(
            "OPENLCA_IPC_SESSION_BUDGET_SEC", DEFAULT_LONG_SESSION_BUDGET_SEC
        )
        return max(budget, long_read_sec() + 1.0)
    return DEFAULT_SHORT_SESSION_BUDGET_SEC


def ipc_tool_timeout_max_sec() -> float:
    env_cap = _env_float(
        "OPENLCA_IPC_SESSION_BUDGET_SEC", DEFAULT_LONG_SESSION_BUDGET_SEC
    )
    return min(env_cap, IPC_TOOL_TIMEOUT_MAX_SEC)


def host_session_budget_sec() -> float:
    """Configured maximum IPC session budget for one long-running tool call."""
    return session_budget_sec(long_running=True)


def resolve_ipc_tool_timeout_sec(requested: int | None) -> float:
    """Map optional agent timeout_sec to the effective session budget (min with host cap)."""
    host_cap = host_session_budget_sec()
    if requested is None:
        effective = host_cap
    else:
        agent = max(
            IPC_TOOL_TIMEOUT_MIN_SEC,
            min(float(requested), IPC_TOOL_TIMEOUT_MAX_SEC),
        )
        effective = min(agent, host_cap)
    return max(effective, long_read_sec() + 1.0)


def describe_ipc_session_budget(requested: int | None) -> dict[str, float | None]:
    """Return host cap, agent request, and effective session budget for tool results."""
    host_cap = host_session_budget_sec()
    agent: float | None
    if requested is None:
        agent = None
        effective = host_cap
    else:
        agent = max(
            IPC_TOOL_TIMEOUT_MIN_SEC,
            min(float(requested), IPC_TOOL_TIMEOUT_MAX_SEC),
        )
        effective = min(agent, host_cap)
    effective = max(effective, long_read_sec() + 1.0)
    return {
        "host_session_budget_sec": host_cap,
        "agent_timeout_sec": agent,
        "effective_session_budget_sec": effective,
    }


@contextmanager
def ipc_budget_scope(budget_sec: float):
    token = _ipc_budget_override.set(budget_sec)
    try:
        yield
    finally:
        _ipc_budget_override.reset(token)


def mcp_tool_timeout_sec() -> int:
    return int(session_budget_sec(long_running=True) + MCP_TIMEOUT_BUFFER_SEC)


def ipc_tool_profile(name: str) -> IpcToolProfile:
    try:
        return IPC_TOOL_PROFILES[name]
    except KeyError as exc:
        raise ValueError(f"unregistered control_openlca tool profile: {name}") from exc


def ipc_tool_is_long_running(name: str) -> bool:
    return ipc_tool_profile(name) == "long"


def session_request_timeout() -> TimeoutValue:
    """HTTP timeout for a new IPC client: per-request read, not shrinking budget."""
    from .timeout_policy import active_read_sec, resolve_http_read_timeout

    return resolve_http_read_timeout(read_sec=active_read_sec())


def read_request_timeout() -> TimeoutValue:
    return (2.0, read_sec())


def long_request_timeout() -> TimeoutValue:
    return (2.0, long_read_sec())


def reload_ipc_timeout_settings() -> None:
    """Re-read OPENLCA_IPC_* env vars into module-level timeout tuples."""
    global READ_REQUEST_TIMEOUT, LONG_REQUEST_TIMEOUT
    READ_REQUEST_TIMEOUT = read_request_timeout()
    LONG_REQUEST_TIMEOUT = long_request_timeout()


READ_REQUEST_TIMEOUT: TimeoutValue = read_request_timeout()
LONG_REQUEST_TIMEOUT: TimeoutValue = long_request_timeout()


class OpenLCARequestError(RuntimeError):
    """Raised when the IPC endpoint returns an invalid JSON-RPC response."""


def is_not_found_rpc_error(error: object) -> bool:
    """True for olca-ipc's formatted JSON-RPC not-found error (``"404: ..."``)."""
    return str(error or "").strip().startswith("404:")


class _TimeoutHTTPAdapter(HTTPAdapter):
    """Apply a default timeout without enabling automatic POST retries."""

    def __init__(self, timeout: TimeoutValue | None) -> None:
        # None = follow the active ipc_read_scope per request (e.g. the
        # ProductSystem 300 s scope); an explicit value (health probes) is fixed.
        self.timeout = timeout
        super().__init__(max_retries=0)

    def send(self, request, **kwargs):
        from .timeout_policy import resolve_http_read_timeout

        if kwargs.get("timeout") is None:
            if self.timeout is None:
                kwargs["timeout"] = resolve_http_read_timeout()
                return super().send(request, **kwargs)
            kwargs["timeout"] = self.timeout
        value = kwargs["timeout"]
        if isinstance(value, tuple):
            connect, read = value[0], value[1]
            kwargs["timeout"] = resolve_http_read_timeout(
                read_sec=read, connect_sec=connect
            )
        else:
            kwargs["timeout"] = resolve_http_read_timeout(read_sec=float(value))
        return super().send(request, **kwargs)


class BoundedIPCClient(olca_ipc.Client):
    """olca-ipc client with bounded HTTP requests and explicit cleanup."""

    def __init__(
        self,
        endpoint: str | int = 8080,
        *,
        timeout: TimeoutValue | None = READ_REQUEST_TIMEOUT,
    ) -> None:
        guard_live_openlca(_endpoint_port(endpoint))
        super().__init__(endpoint)
        adapter = _TimeoutHTTPAdapter(timeout)
        self._s.mount("http://", adapter)
        self._s.mount("https://", adapter)

    def rpc_call(self, method, params=None):
        if method in ("data/create/system", "data/delete", "data/put/source-file"):
            # create/system inserts ProductSystem.of(process) into the root
            # before auto-linking. A later move cannot make that safe.
            raise PermissionError(f"Unsafe openLCA RPC disabled: {method}")
        if method == "data/put":
            from .category import locked_category

            category = (params or {}).get("category")
            if not category or locked_category(category) != category:
                raise PermissionError("Missing openLCA project category")
            kind = params.get("@type")
            uid = params.get("@id")
            if (
                kind
                not in ("ProductSystem", "Process", "Flow", "FlowProperty", "UnitGroup")
                or not uid
            ):
                raise PermissionError("Unsupported openLCA write")
            if self.get(getattr(olca_schema, kind), uid) is not None:
                raise PermissionError(
                    "Refusing to overwrite an existing openLCA object"
                )
        result, error = super().rpc_call(method, params)
        if error:
            # olca-ipc otherwise turns several RPC failures into empty lists/None.
            raise OpenLCARequestError(f"openLCA {method} failed at {self.url}: {error}")
        return result, None

    def get(self, model_type, uid=None, name=None):
        """Return None only for a definite not-found; raise on any other error.

        openLCA answers ``data/get`` for an unknown @id with JSON-RPC error
        ``{"code": 404, "message": "resource not found"}`` (HTTP 200), which
        olca-ipc formats as ``"404: resource not found"``. That is "does not
        exist". Timeouts, connection errors and other RPC errors still raise.
        """
        if not uid and not name:
            return None
        params = {"@type": model_type.__name__}
        if uid is not None:
            params["@id"] = uid
        if name is not None:
            params["name"] = name
        result, error = olca_ipc.Client.rpc_call(self, "data/get", params)
        if error:
            if is_not_found_rpc_error(error):
                return None
            raise OpenLCARequestError(f"openLCA data/get failed at {self.url}: {error}")
        return model_type.from_dict(result)

    def create_categorized_product_system(
        self,
        root: olca_schema.Process,
        config: olca_schema.LinkingConfig,
        category: str,
        *,
        record: Callable[[dict], None],
    ) -> str:
        """Journal the native ID and first observed category before any repair."""
        from .category import locked_category

        target = locked_category(category)
        if not callable(record):
            raise ValueError("缺少产品系统写库记录接口")
        if not root or not root.id or root.category != target:
            raise PermissionError(
                "Refusing to create ProductSystem from a process outside the project category"
            )
        saved_root = self.get(olca_schema.Process, root.id)
        if (
            not saved_root
            or saved_root.id != root.id
            or saved_root.name != root.name
            or saved_root.category != target
        ):
            raise PermissionError(
                "Refusing to create ProductSystem: root process not verified in project category"
            )
        result, error = olca_ipc.Client.rpc_call(
            self,
            "data/create/system",
            {
                "process": root.to_ref().to_dict(),
                "config": config.to_dict(),
            },
        )
        if error:
            raise OpenLCARequestError(
                f"openLCA data/create/system failed at {self.url}: {error}"
            )
        sid = (result or {}).get("@id") if isinstance(result, dict) else None
        if not isinstance(sid, str) or not sid.strip():
            raise ValueError("产品系统创建结果不明，请核查，禁止重试")
        # Persist first. A failed read or category update must not lose this ID.
        record(dict(phase="created", id=sid))
        raw, get_err = olca_ipc.Client.rpc_call(
            self, "data/get", {"@type": "ProductSystem", "@id": sid}
        )
        if get_err or not isinstance(raw, dict) or raw.get("@id") != sid:
            raise OpenLCARequestError(
                f"openLCA data/get ProductSystem failed at {self.url}: {get_err}"
            )
        ref_proc = raw.get("refProcess") or {}
        if (
            raw.get("@type") != "ProductSystem"
            or raw.get("name") != root.name
            or not isinstance(ref_proc, dict)
            or ref_proc.get("@id") != root.id
        ):
            raise PermissionError(
                "Created ProductSystem identity mismatch; refusing category update"
            )
        existing_cat = raw.get("category")
        record(dict(phase="first_read", id=sid, observed_category=existing_cat))
        if existing_cat not in (None, "", target):
            raise PermissionError(
                f"Created ProductSystem has unexpected category {existing_cat!r}"
            )
        if existing_cat != target:
            raw["category"] = locked_category(target)
            put_res, put_err = olca_ipc.Client.rpc_call(self, "data/put", raw)
            if put_err or not isinstance(put_res, dict) or put_res.get("@id") != sid:
                raise OpenLCARequestError(
                    f"openLCA data/put ProductSystem category failed at {self.url}: {put_err}"
                )
        desc = self.get_descriptor(olca_schema.ProductSystem, sid)
        if not desc or desc.id != sid or desc.category != target:
            raise ValueError("ProductSystem 分类归属回读不符，停止写入")
        return sid

    def close(self) -> None:
        self._s.close()


def build_endpoint(host: str, port: int) -> str:
    """Validate and build an openLCA IPC endpoint URL."""
    if not isinstance(host, str) or not host.strip():
        raise ValueError("openLCA IPC host must not be empty")
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        raise ValueError("openLCA IPC port must be an integer between 1 and 65535")

    normalized_host = host.strip()
    if "://" in normalized_host or any(char in normalized_host for char in "/?#@"):
        raise ValueError("openLCA IPC host must be a hostname or IP address, not a URL")
    if normalized_host.startswith("[") and normalized_host.endswith("]"):
        normalized_host = normalized_host[1:-1]
    url_host = f"[{normalized_host}]" if ":" in normalized_host else normalized_host
    return f"http://{url_host}:{port}"


LIVE_OPENLCA_PORTS_ENV = "LCA_TEST_FORBIDDEN_OPENLCA_PORTS"
DEFAULT_LIVE_OPENLCA_PORT = 8080


class LiveOpenLCAForbiddenError(RuntimeError):
    """A test tried to open an IPC client against the real openLCA port."""


def forbidden_test_ports() -> set[int]:
    ports = {DEFAULT_LIVE_OPENLCA_PORT}
    for item in os.getenv(LIVE_OPENLCA_PORTS_ENV, "").split(","):
        item = item.strip()
        if item.isdigit():
            ports.add(int(item))
    return ports


def _endpoint_port(endpoint: str | int) -> int | None:
    if isinstance(endpoint, int):
        return endpoint
    tail = str(endpoint).rstrip("/").rsplit(":", 1)[-1]
    return int(tail) if tail.isdigit() else None


def guard_live_openlca(port: int | None) -> None:
    """Under pytest, refuse any IPC client that targets the real openLCA port."""
    if "PYTEST_CURRENT_TEST" not in os.environ:
        return
    if port in forbidden_test_ports():
        raise LiveOpenLCAForbiddenError(
            f"tests must not connect to the real openLCA IPC port {port}; use a fake client"
        )


def create_ipc_client(
    host: str,
    port: int,
    *,
    timeout: TimeoutValue | None = None,
) -> BoundedIPCClient:
    """Create a bounded IPC client without performing a database request.

    Omit ``timeout`` to resolve the read timeout per request from the active
    ``ipc_read_scope`` (default ``OPENLCA_TIMEOUT_REQUEST_S``; ProductSystem
    create/put use ``OPENLCA_TIMEOUT_PRODUCT_SYSTEM_S``), still failing fast when
    the session budget cannot fit it. Health probes must pass
    ``HEALTH_REQUEST_TIMEOUT`` explicitly.
    """
    return BoundedIPCClient(build_endpoint(host, port), timeout=timeout)


def resolve_model_type(test_model_type: type | str) -> type:
    """Resolve an olca-schema class passed directly or by class name."""
    if isinstance(test_model_type, str):
        mapped_type = getattr(olca_schema, test_model_type, None)
        if isinstance(mapped_type, type):
            return mapped_type
        raise ValueError(f"Unknown olca model type: {test_model_type}")
    return test_model_type


def probe_ipc(
    host: str,
    port: int,
    test_model_type: type | str = olca_schema.Currency,
    *,
    timeout: TimeoutValue = HEALTH_REQUEST_TIMEOUT,
):
    """Create a client and verify that the active database answers JSON-RPC."""
    model_type = resolve_model_type(test_model_type)
    client = create_ipc_client(host, port, timeout=timeout)
    try:
        _, error = client.rpc_call(
            "data/get/descriptors",
            {"@type": model_type.__name__},
        )
    except Exception:
        close_ipc_client(client)
        raise
    if error:
        close_ipc_client(client)
        raise OpenLCARequestError(error)
    return client


def close_ipc_client(client: object | None) -> None:
    """Close a client when its implementation exposes an explicit close hook."""
    close = getattr(client, "close", None)
    if callable(close):
        close()


def connection_error_kind(exc: BaseException) -> str:
    """Return a stable error category for health-check evidence."""
    if isinstance(exc, requests.Timeout):
        return "timeout"
    if isinstance(exc, requests.ConnectionError):
        return "connection_error"
    if isinstance(exc, OpenLCARequestError):
        return "rpc_error"
    return "error"


def is_transport_error(exc: BaseException) -> bool:
    """Return whether retrying further operations on this connection is unsafe."""
    return isinstance(exc, (requests.Timeout, requests.ConnectionError))


def connect_ipc(
    host,
    port,
    test_model_type,
    *,
    timeout: TimeoutValue | None = None,
) -> BoundedIPCClient:
    endpoint = build_endpoint(host, port)
    print(f"Connecting to openLCA IPC Server ({endpoint})...")

    try:
        model_type = resolve_model_type(test_model_type)
        if not isinstance(model_type, type):
            raise TypeError("test_model_type must resolve to an olca_schema class")
    except (AttributeError, TypeError) as e:
        print(
            f"\n[CODE ERROR] Invalid test_model_type. It must be an olca_schema class, such as olca_schema.ProductSystem: {e}"
        )
        raise e

    total_attempts = HEALTH_RECONNECTS + 1
    for attempt in range(1, total_attempts + 1):
        try:
            probe_client = probe_ipc(host, port, olca_schema.Currency)
            close_ipc_client(probe_client)
            client = create_ipc_client(host, port, timeout=timeout)
            print(f"IPC connection established after {attempt} attempt(s).")
            return client
        except Exception as e:
            if attempt < total_attempts:
                print(
                    f"[WARNING] IPC probe {attempt}/{total_attempts} failed: {e}; "
                    "reconnecting..."
                )
                time.sleep(HEALTH_BACKOFF_SECONDS[attempt - 1])
                continue
            print(
                "\n[ERROR] Failed to connect to openLCA IPC Server after "
                f"{total_attempts} attempts: {e}"
            )
            print("Please check:")
            print("  1. The openLCA desktop application is running.")
            print(
                f"  2. Tools -> Developer Tools -> IPC Server is enabled on port {port}."
            )
            sys.exit(1)
    raise RuntimeError("failed to connect to openLCA IPC server")
