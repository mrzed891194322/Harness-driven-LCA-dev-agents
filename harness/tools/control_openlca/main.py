# ruff: noqa: E402
"""Standalone openLCA MCP. Inputs and journal location are supplied explicitly."""

from __future__ import annotations

import functools
import inspect
import os
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Any, Literal

from mcp.server import MCPServer
from mcp_types import ToolAnnotations
from pydantic import Field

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

from harness.tools.shared.control_openlca import (
    operations,
    provider,
    readonly,
    system_model,
    system_receipts,
    system_solver,
)
from harness.tools.shared.control_openlca.calculate import (
    calculate_product_system as run_calculate_product_system,
)
from harness.tools.shared.control_openlca.category import locked_category
from harness.tools.shared.control_openlca.cleanup import run_cleanup_output
from harness.tools.shared.control_openlca.connection import (
    describe_ipc_session_budget,
    ipc_budget_scope,
    ipc_tool_is_long_running,
    ipc_tool_profile,
    resolve_ipc_tool_timeout_sec,
)
from harness.tools.shared.control_openlca.graph import (
    get_model_graph as run_get_model_graph,
)
from harness.tools.shared.control_openlca.guard import serialized_ipc
from harness.tools.shared.control_openlca.path_scope import check_path_args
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
from harness.tools.shared.control_openlca.system_receipts import Section
from harness.tools.shared.control_openlca.system_solver import FlowTarget, Perturbation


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
                    result["applied_timeout_sec"] = int(budget)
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
        "category, lci_dir). Same-run LCI rework may change file content and "
        "overwrites entities in this LCI by UUID; other entities in the target category are never "
        "deleted and are listed read-only by preflight_import_lci as retained_project_entities; "
        "import_lci(resume_operation_id=...) skips unchanged entities. "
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
        "按名称片段 search 查库。查供方用 entity_type=Process，地区码单填 location，"
        "留空 target_category。limit 是上限，续页传 offset=next_offset。"
        "用 get_process_details(process_id) 核对参考流，再用 inspect_provider 查证。"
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
    limit: Annotated[int, Field(ge=1, le=readonly.MAX_QUERY_LIMIT)] = 6,
    offset: Annotated[int, Field(ge=0)] = 0,
    target_category: str = "",
    timeout_sec: int | None = None,
    location: Annotated[str, Field(description="库内地区码，忽略大小写精确匹配")] = "",
) -> dict[str, Any]:
    """Query entity descriptors by a case-insensitive name substring."""
    host, port = _endpoint_config()
    try:
        category = _target_category(target_category)
    except ValueError:
        return {
            "ok": False,
            "error": "请留空 target_category。地区码填 location，名称片段填 search。",
        }
    return run_query_descriptors(
        host=host,
        port=port,
        entity_type=entity_type,
        search=search,
        limit=limit,
        offset=offset,
        target_category=category,
        location=location,
        compact=True,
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
        "Inspect the intended process_id and flow_id before adopting a provider. "
        "Read the actual flow definition, quantitative reference unit and amount, "
        "location, period and direct mass-distance inputs. Confirm the amount basis "
        "and leg coverage independently. Missing evidence is not a negative finding. "
        "Returns provider_receipt_id on a verified pair in a configured run."
    ),
    annotations=READ_ONLY_ANNOTATIONS,
    structured_output=True,
)
@provider.with_receipt
@ipc_tool("inspect_provider")
def inspect_provider(
    process_id: str,
    flow_id: str,
    timeout_sec: int | None = None,
) -> dict[str, Any]:
    """Query a single quantitative reference with its supporting evidence."""
    host, port = _endpoint_config()
    return provider.inspect_provider(
        host, port, process_id, flow_id, _target_category("")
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
        "the entities to create/overwrite plus retained_project_entities (target-category "
        "entities in the database that are not in this LCI; informational only, never "
        "deleted). This tool performs no database writes. "
        "lci_dir must be readable by the caller and operation_dir must be inside the "
        "caller's own workspace/runs/<workflow>/<node>/<agent>/ directory; the returned preflight_id is "
        "required by import_lci. "
        "Optional timeout_sec (300-7200) sets the IPC session budget for slow databases."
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
    timeout_sec: int | None = None,
) -> dict[str, Any]:
    """Inspect an LCI directory and save a preflight in the supplied journal."""
    host, port = _endpoint_config()
    return operations.preflight(
        host=host,
        port=port,
        lci_dir=Path(lci_dir),
        target_category=_target_category(target_category),
        operation_dir=Path(operation_dir),
        run_id=scope_id,
    )


@mcp.tool(
    description=(
        "Import the supplied LCI directory after rerunning preflight. Pass the same "
        "lci_dir, operation_dir and scope_id as preflight_import_lci, its preflight_id, "
        "and a stable request_id. A timeout is not a cancellation: read "
        "get_import_operation before any retry, never blindly re-import. Preflight scope "
        "(run, endpoint, category, lci_dir) must match; LCI file content may "
        "change within the same run and updates entities by UUID in the target category. "
        "Import never deletes other entities in the target category. "
        "Use resume_operation_id after partial_failure; resume skips unchanged entities. "
        "Optional timeout_sec (300-7200) extends the IPC session budget; do not wrap "
        "this tool in shell timeout."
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
    resume_operation_id: str | None = None,
    timeout_sec: int | None = None,
) -> dict[str, Any]:
    """Import only after a matching fresh preflight; persist request identity."""
    host, port = _endpoint_config()
    return operations.import_request(
        host=host,
        port=port,
        lci_dir=Path(lci_dir),
        target_category=_target_category(target_category),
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


@mcp.tool(
    description=(
        "Inspect an exact product system UUID and its target unit and model graph. "
        "Optional impact_method_id lists its impact categories. Parameters default "
        "to the reference process, or specify context_id for another member process. "
        "Use scope=global without context_id to inspect database globals."
    ),
    annotations=READ_ONLY_ANNOTATIONS,
    structured_output=True,
)
@ipc_tool("inspect_system")
def inspect_system(
    product_system_id: str,
    impact_method_id: str | None = None,
    context_id: str | None = None,
    scope: Literal["process", "global"] = "process",
    offset: int = 0,
    limit: int = 20,
    timeout_sec: int | None = None,
) -> dict[str, Any]:
    return system_model.inspect_system(
        *_endpoint_config(),
        product_system_id,
        impact_method_id,
        context_id,
        scope,
        offset,
        limit,
    )


@mcp.tool(
    description=(
        "Read-only calculation of full LCI for amount in the product system target unit, "
        "plus LCIA if impact_method_id is provided. Select up to 10 flow_ids and/or "
        "impact_ids for direct process contributions. For a non-unique environmental flow "
        "use {flow_id,direction,location_id}. A single parameter with name, baseline, "
        "low, high and optional process context_id recalculates these targets. "
        "No context_id means global. Read all rows via read_system_result."
    ),
    annotations=READ_ONLY_ANNOTATIONS,
    structured_output=True,
)
@ipc_tool("solve_system")
def solve_system(
    product_system_id: str,
    amount: float,
    impact_method_id: str | None = None,
    flow_ids: list[str | FlowTarget] | None = None,
    impact_ids: list[str] | None = None,
    parameter: Perturbation | None = None,
    timeout_sec: int | None = None,
) -> dict[str, Any]:
    return system_solver.solve_system(
        *_endpoint_config(),
        product_system_id,
        amount,
        impact_method_id,
        flow_ids,
        impact_ids,
        parameter,
    )


@mcp.tool(
    description=(
        "Page through a system calculation receipt in this run, using section, "
        "offset and limit (1-50). Optional search filters names and IDs. "
        "The contributions table omits exactly zero terms."
    ),
    annotations=READ_ONLY_ANNOTATIONS,
    structured_output=True,
)
def read_system_result(
    system_receipt_id: str,
    section: Section,
    offset: int = 0,
    limit: int = 20,
    search: str = "",
) -> dict[str, Any]:
    return system_receipts.read_system_result(
        system_receipt_id, section, offset, limit, search
    )


@mcp.tool(
    description=(
        "Create ONE persistent, auto-linked product system for a separately authorized "
        "reference process UUID, preferring default providers and unit processes. "
        "Prefer reusing an existing product system. Never retry an uncertain create."
    ),
    annotations=DESTRUCTIVE_ANNOTATIONS,
    structured_output=True,
)
@ipc_tool("create_system")
def create_system(
    reference_process_id: str, timeout_sec: int | None = None
) -> dict[str, Any]:
    return system_model.create_system(*_endpoint_config(), reference_process_id)


if __name__ == "__main__":
    mcp.run()
