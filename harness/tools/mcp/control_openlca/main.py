# ruff: noqa: E402
"""Standalone openLCA MCP. Inputs and journal location are supplied explicitly."""

from __future__ import annotations

from harness.tools.shared.control_openlca.category import locked_category

import functools
import inspect
import os
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal

from mcp.server import MCPServer
from mcp_types import ToolAnnotations

PROJECT_ROOT = next(
    parent
    for parent in Path(__file__).resolve().parents
    if (parent / "pyproject.toml").is_file()
)
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
if str(PROJECT_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT / "src"))

from backend.settings import load_flat

for _key, _value in load_flat(PROJECT_ROOT).items():
    os.environ.setdefault(_key, _value)

from harness.tools.shared.control_openlca import operations, readonly
from harness.tools.shared.control_openlca.cleanup import run_cleanup_output
from harness.tools.shared.control_openlca.path_scope import check_path_args
from harness.tools.shared.control_openlca.connection import (
    describe_ipc_session_budget,
    ipc_budget_scope,
    ipc_tool_is_long_running,
    ipc_tool_profile,
    resolve_ipc_tool_timeout_sec,
)
from harness.tools.shared.control_openlca.guard import serialized_ipc
from harness.tools.shared.control_openlca.readonly import (
    get_flow_providers as run_get_flow_providers,
)
from harness.tools.shared.control_openlca.readonly import (
    get_process_details as run_get_process_details,
)
from harness.tools.shared.control_openlca.readonly import (
    health_check as run_health_check,
)
from harness.tools.shared.control_openlca.readonly import (
    query_descriptors as run_query_descriptors,
)
from harness.tools.shared.control_openlca.calculate import (
    calculate_product_system as run_calculate_product_system,
)
from harness.tools.shared.control_openlca.graph import (
    get_model_graph as run_get_model_graph,
)


def ipc_tool(name):
    """Apply only IPC serialization and time budgets; no workflow policy."""

    def decorate(function):
        @functools.wraps(function)
        def wrapped(*args, **kwargs):
            bound = inspect.signature(function).bind(*args, **kwargs)
            bound.apply_defaults()
            params = dict(bound.arguments)
            check_path_args(params)
            timeout = params.pop("timeout_sec", None)
            profile = ipc_tool_profile(name)
            if profile == "none":
                return function(**params)
            host, port = _endpoint_config()
            runner: Callable[..., Any] = serialized_ipc(
                lambda host, port: function(**params),
                long_running=ipc_tool_is_long_running(name),
                operation=name,
            )
            if profile == "long":
                budget = resolve_ipc_tool_timeout_sec(timeout)
                with ipc_budget_scope(budget):
                    result = runner(host, port)
                if isinstance(result, dict):
                    meta = describe_ipc_session_budget(timeout)
                    result["applied_timeout_sec"] = int(
                        meta["effective_session_budget_sec"]
                    )
                    result.update(meta)
                return result
            return runner(host, port)

        return wrapped

    return decorate


mcp = MCPServer(
    "openLCA-Control",
    instructions=(
        "Independent access to the openLCA IPC Server configured "
        "with OPENLCA_IPC_HOST and OPENLCA_IPC_PORT. import_lci and cleanup_output "
        "are destructive; import_lci requires matching preflight scope (run, endpoint, "
        "database, category, lci_dir). Same-run LCI rework may change file content and "
        "overwrites this run's entities by UUID; import_lci(resume_operation_id=...) skips unchanged entities. "
        "Long-running tools accept optional timeout_sec (300-7200) for IPC session "
        "budget and per-request HTTP reads; do not wrap tools in shell timeout."
    ),
)

READ_ONLY_ANNOTATIONS = ToolAnnotations(
    read_only_hint=True,
    destructive_hint=False,
    idempotent_hint=True,
    open_world_hint=True,
)

DESTRUCTIVE_ANNOTATIONS = ToolAnnotations(
    read_only_hint=False,
    destructive_hint=True,
    idempotent_hint=False,
    open_world_hint=True,
)


def _endpoint_config() -> tuple[str, int]:
    host = os.getenv("OPENLCA_IPC_HOST", "127.0.0.1").strip()
    port_text = os.getenv("OPENLCA_IPC_PORT", "8080").strip()
    try:
        port = int(port_text)
    except ValueError as exc:
        raise ValueError("OPENLCA_IPC_PORT must be an integer") from exc
    return host, port


def _target_category(target_category: str) -> str:
    return locked_category(target_category)


def _env_database_mismatch(database_name: str | None) -> dict[str, Any] | None:
    """Reject explicit database_name that disagrees with host-injected identity (§3.11 P1c)."""
    from harness.tools.shared.control_openlca import category, importer

    host, port = _endpoint_config()
    injected_label, _source = importer._active_database_label(
        f"http://{host}:{port}", None
    )
    param = (database_name or "").strip()
    if param and injected_label and param != injected_label:
        return {
            "status": "env_config_error",
            "detail": {
                "code": "env_database_mismatch",
                "expected": injected_label,
                "got": param,
                "source": _source,
            },
        }
    # When param empty, importer resolves; mismatch only when both sides are explicit.
    if param and not injected_label:
        configured = category.configured_database_name()
        env_label = os.getenv("OPENLCA_DATABASE_NAME", "").strip()
        expected = env_label or (configured or "")
        if expected and param != expected:
            return {
                "status": "env_config_error",
                "detail": {
                    "code": "env_database_mismatch",
                    "expected": expected,
                    "got": param,
                },
            }
    return None


@mcp.tool(
    description=(
        "Check whether the configured openLCA IPC Server and active database "
        "respond, retrying with three fresh clients after the first failed probe. "
        "Call it before the first other openLCA tool; if it fails, report and stop."
    ),
    annotations=READ_ONLY_ANNOTATIONS,
    structured_output=True,
)
@ipc_tool("health_check")
def health_check() -> dict[str, Any]:
    """Check the configured openLCA IPC Server without modifying data."""
    host, port = _endpoint_config()
    return run_health_check(host, port)


@mcp.tool(
    description=(
        "Search descriptors in the active openLCA database and return names, UUIDs, "
        "categories, outside_project (relative to target_category), and pagination "
        "metadata. Results are paginated: no match on one page does not mean the "
        "entity is absent. Optional timeout_sec (300-7200) sets the IPC session budget for "
        "large databases."
    ),
    annotations=READ_ONLY_ANNOTATIONS,
    structured_output=True,
)
@ipc_tool("query_descriptors")
def query_descriptors(
    entity_type: Literal[
        "Process",
        "Flow",
        "ProductSystem",
        "ImpactMethod",
        "FlowProperty",
        "UnitGroup",
        "Actor",
        "Source",
        "Project",
        "Location",
        "Currency",
        "SocialIndicator",
    ],
    search: str = "",
    limit: int = 50,
    offset: int = 0,
    target_category: str = "",
    timeout_sec: int | None = None,
) -> dict[str, Any]:
    """Query entity descriptors by a case-insensitive name substring."""
    host, port = _endpoint_config()
    return run_query_descriptors(
        host=host,
        port=port,
        entity_type=entity_type,
        search=search,
        limit=limit,
        offset=offset,
        target_category=_target_category(target_category),
    )


@mcp.tool(
    description=(
        "Read one exact openLCA Process UUID and return compact process metadata, "
        "location, quantitative-reference exchanges, and outside_project relative "
        "to target_category. Optional timeout_sec (300-7200) sets the IPC session "
        "budget."
    ),
    annotations=READ_ONLY_ANNOTATIONS,
    structured_output=True,
)
@ipc_tool("get_process_details")
def get_process_details(
    process_id: str,
    target_category: str = "",
    timeout_sec: int | None = None,
) -> dict[str, Any]:
    """Read compact details for one exact Process UUID."""
    host, port = _endpoint_config()
    return run_get_process_details(
        host, port, process_id, target_category=_target_category(target_category)
    )


@mcp.tool(
    description=(
        "List the exact openLCA Process providers for one Flow UUID, with compact "
        "provider UUID, name, category, location, flow reference, and pagination. "
        "Optional timeout_sec (300-7200) sets the IPC session budget."
    ),
    annotations=READ_ONLY_ANNOTATIONS,
    structured_output=True,
)
@ipc_tool("get_flow_providers")
def get_flow_providers(
    flow_id: str,
    location: str = "",
    limit: int = 50,
    offset: int = 0,
    timeout_sec: int | None = None,
) -> dict[str, Any]:
    """Query provider candidates for one exact Flow UUID."""
    host, port = _endpoint_config()
    return run_get_flow_providers(
        host=host,
        port=port,
        flow_id=flow_id,
        location=location,
        limit=limit,
        offset=offset,
        target_category=_target_category(""),
    )


@mcp.tool(
    description=(
        "Read and validate the supplied LCI directory, "
        "inspect the active database and target category, and list "
        "create/overwrite/delete scope. This tool performs no database writes. "
        "lci_dir must be readable by the caller and operation_dir must be inside the "
        "caller's own workspace/runs/<node>/ directory; the returned preflight_id is "
        "required by import_lci. "
        "Optional timeout_sec (300-7200) sets the IPC session budget for slow databases. "
        "database_name: active DB label when known; else OPENLCA_DATABASE_NAME (env, "
        "including from config.toml via MCP startup) or openlca.database_name in config.toml."
    ),
    annotations=READ_ONLY_ANNOTATIONS,
    structured_output=True,
)
@ipc_tool("preflight_import_lci")
def preflight_import_lci(
    lci_dir: str,
    target_category: str,
    operation_dir: str,
    scope_id: str,
    database_name: str | None = None,
    timeout_sec: int | None = None,
) -> dict[str, Any]:
    """Inspect an LCI directory and save a preflight in the supplied journal."""
    mismatch = _env_database_mismatch(database_name)
    if mismatch:
        return mismatch
    host, port = _endpoint_config()
    return operations.preflight(
        host=host,
        port=port,
        lci_dir=Path(lci_dir),
        target_category=_target_category(target_category),
        database_name=database_name,
        operation_dir=Path(operation_dir),
        run_id=scope_id,
    )


@mcp.tool(
    description=(
        "Import the supplied LCI directory after rerunning preflight. Pass the same "
        "lci_dir, operation_dir and scope_id as preflight_import_lci, its preflight_id, "
        "and a stable request_id. A timeout is not a cancellation: read "
        "get_import_operation before any retry, never blindly re-import. Preflight scope "
        "(run, endpoint, database, category, lci_dir) must match; LCI file content may "
        "change within the same run and updates entities by UUID in the target category. "
        "Use resume_operation_id after partial_failure; resume skips unchanged entities. "
        "Optional timeout_sec (300-7200) extends the IPC session budget; do not wrap "
        "this tool in shell timeout. database_name identity resolution matches preflight_import_lci."
    ),
    annotations=DESTRUCTIVE_ANNOTATIONS,
    structured_output=True,
)
@ipc_tool("import_lci")
def import_lci(
    request_id: str,
    preflight_id: str,
    lci_dir: str,
    target_category: str,
    operation_dir: str,
    scope_id: str,
    database_name: str | None = None,
    resume_operation_id: str | None = None,
    timeout_sec: int | None = None,
) -> dict[str, Any]:
    """Import only after a matching fresh preflight; persist request identity."""
    mismatch = _env_database_mismatch(database_name)
    if mismatch:
        return mismatch
    host, port = _endpoint_config()
    return operations.import_request(
        host=host,
        port=port,
        lci_dir=Path(lci_dir),
        target_category=_target_category(target_category),
        database_name=database_name,
        operation_dir=Path(operation_dir),
        run_id=scope_id,
        request_id=request_id,
        preflight_id=preflight_id,
        resume_operation_id=resume_operation_id,
    )


@mcp.tool(
    description=(
        "Read the persisted import journal. Use this after a timeout before deciding "
        "whether another destructive call is safe."
    ),
    annotations=READ_ONLY_ANNOTATIONS,
    structured_output=True,
)
@ipc_tool("get_import_operation")
def get_import_operation(
    operation_dir: str,
    scope_id: str,
    request_id: str | None = None,
    operation_id: str | None = None,
) -> dict[str, Any]:
    """Read a journal without database writes."""
    return operations.get_operation(
        Path(operation_dir),
        run_id=scope_id,
        request_id=request_id,
        operation_id=operation_id,
    )


@mcp.tool(
    description=(
        "Read a Product System model graph from the active database and report "
        "nodes (with category/outside_project when known), edges, broken links, "
        "and disconnected nodes. Optional timeout_sec (300-7200) sets the IPC "
        "session budget and the Product System HTTP read."
    ),
    annotations=READ_ONLY_ANNOTATIONS,
    structured_output=True,
)
@ipc_tool("get_model_graph")
def get_model_graph(
    product_system: str,
    expected_process_ids: list[str] | None = None,
    target_category: str = "",
    timeout_sec: int | None = None,
) -> dict[str, Any]:
    """Read and validate an openLCA Product System graph."""
    host, port = _endpoint_config()
    return run_get_model_graph(
        host,
        port,
        product_system,
        expected_process_ids=expected_process_ids,
        target_category=_target_category(target_category),
    )


@mcp.tool(
    description=(
        "Calculate LCIA results for a Product System and Impact Method, returning "
        "category names, UUIDs, amounts, units, settings, and resource-release status. "
        "Save the returned result unmodified as raw evidence; reported numbers must come from it. "
        "Optional timeout_sec (300-7200) sets the IPC session budget."
    ),
    annotations=READ_ONLY_ANNOTATIONS,
    structured_output=True,
)
@ipc_tool("calculate_product_system")
def calculate_product_system(
    product_system: str,
    impact_method: str,
    amount: float = 1.0,
    allocation: Literal["physical", "economic", "causal", "none", "default"]
    | None = None,
    regionalized: bool = False,
    costs: bool = False,
    parameters: dict[str, float] | None = None,
    timeout_sec: int | None = None,
) -> dict[str, Any]:
    """Calculate a Product System and always attempt to release the result handle."""
    host, port = _endpoint_config()
    return run_calculate_product_system(
        host=host,
        port=port,
        product_system=product_system,
        impact_method=impact_method,
        amount=amount,
        allocation=allocation,
        regionalized=regionalized,
        costs=costs,
        parameters=parameters,
    )


@mcp.tool(
    description=(
        "Preview or delete ProductSystem, Process, and Flow entities under the "
        "configured project category. Use confirm=false to list scope only; "
        "confirm=true executes deletion. Optional timeout_sec (300-7200) sets the IPC "
        "session budget."
    ),
    annotations=DESTRUCTIVE_ANNOTATIONS,
    structured_output=True,
)
@ipc_tool("cleanup_output")
def cleanup_output(
    target_category: str,
    confirm: bool = False,
    operation_dir: str | None = None,
    timeout_sec: int | None = None,
) -> dict[str, Any]:
    if confirm:
        return {
            "status": "failed",
            "errors": [
                {
                    "message": (
                        "cleanup_output(confirm=true) is host-only; "
                        "agents must use confirm=false preview"
                    )
                }
            ],
        }
    host, port = _endpoint_config()
    category = _target_category(target_category)
    return run_cleanup_output(host, port, category, confirm=False)


@mcp.tool(
    description=(
        "Search up to 50 keywords in one descriptor scan; serial and paginated per "
        "keyword (a page without a match does not mean absence). Prefer this over "
        "repeated query_descriptors calls. Optional timeout_sec (300-7200) sets the IPC session budget."
    ),
    annotations=READ_ONLY_ANNOTATIONS,
    structured_output=True,
)
@ipc_tool("query_descriptors_batch")
def query_descriptors_batch(
    entity_type: str,
    searches: list[str],
    limit: int = 20,
    offset: int = 0,
    timeout_sec: int | None = None,
) -> dict[str, Any]:
    host, port = _endpoint_config()
    return readonly.query_descriptors_batch(
        host,
        port,
        entity_type,
        searches,
        limit,
        offset,
        target_category=_target_category(""),
    )


@mcp.tool(
    description=(
        "Validate up to 200 exact process_id/flow_id pairs (use it when exact Provider "
        "UUIDs are known; use get_flow_providers to discover candidates); repeated processes are "
        "read once. Geography is diagnostic. Optional timeout_sec (300-7200) sets "
        "the IPC session budget."
    ),
    annotations=READ_ONLY_ANNOTATIONS,
    structured_output=True,
)
@ipc_tool("validate_providers_batch")
def validate_providers_batch(
    requirements: list[dict[str, str]],
    timeout_sec: int | None = None,
) -> dict[str, Any]:
    host, port = _endpoint_config()
    return readonly.validate_providers_batch(
        host, port, requirements, target_category=_target_category("")
    )


if __name__ == "__main__":
    mcp.run()
