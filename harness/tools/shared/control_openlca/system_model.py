"""Read an explicit ProductSystem or request one new auto-linked system."""

from __future__ import annotations

import json
import math
import os
from collections import defaultdict
from typing import Literal
from uuid import UUID

import olca_schema as o

from .category import locked_category, require_new
from .connection import build_endpoint, close_ipc_client, create_ipc_client
from .graph import model_graph_from_product_system
from .guard import prior_uncertain_marker
from .lci_inventory import utc_now
from .readonly import _flow_type_name, _is_provider_exchange, database_identity
from .system_links import prepare_system, verify_system
from .system_receipts import directory, save
from .timeout_policy import ipc_read_scope, product_system_read_sec


def exact(client, model_type, uid: str):
    if not isinstance(uid, str) or str(UUID(uid)) != uid.lower():
        raise ValueError(f"{model_type.__name__} requires an exact UUID")
    entity = client.get(model_type, uid)
    if entity is None or entity.id != uid:
        raise ValueError(f"{model_type.__name__} UUID not found: {uid}")
    return entity


def number(value) -> float:
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError("Missing or non-finite numeric result")
    return float(value)


def reference(client, process, exchange_id=None):
    refs = [
        ex
        for ex in process.exchanges or []
        if (
            ex.is_quantitative_reference
            if exchange_id is None
            else ex.internal_id == exchange_id
        )
    ]
    if len(refs) != 1 or not refs[0].flow or not refs[0].flow.id:
        raise ValueError("Cannot identify the reference exchange")
    ref = refs[0]
    kind = _flow_type_name(ref.flow) or _flow_type_name(
        exact(client, o.Flow, ref.flow.id)
    )
    if (
        kind not in ("PRODUCT_FLOW", "WASTE_FLOW")
        or not _is_provider_exchange(ref, kind)
        or number(ref.amount) <= 0
    ):
        raise ValueError(
            "Expected a positive reference product output or treatment input"
        )
    return ref


def _unreachable(system, ref_id):
    """The standard graph check flags isolated vertices, but not disjoint cycles."""
    adjacent = defaultdict(set)
    for link in system.process_links or []:
        if link.process and link.provider:
            adjacent[link.process.id].add(link.provider.id)
    pending, visited = [ref_id], set()
    while pending:
        node = pending.pop()
        if node not in visited:
            visited.add(node)
            pending.extend(adjacent.get(node, ()))
    return sum(p.id not in visited for p in system.processes or [])


def load_model(client, endpoint: str, product_system_id: str):
    with ipc_read_scope(product_system_read_sec()):
        system = exact(client, o.ProductSystem, product_system_id)
    ref_id = getattr(system.ref_process, "id", None)
    exchange_id = getattr(system.ref_exchange, "internal_id", None)
    if not ref_id or exchange_id is None:
        raise ValueError(
            "Product system lacks a reference process or reference exchange"
        )
    process = exact(client, o.Process, ref_id)
    ref = reference(client, process, exchange_id)
    unit = system.target_unit or ref.unit
    prop = system.target_flow_property or ref.flow_property
    if not unit or not unit.id or not unit.name or not prop or not prop.id:
        raise ValueError("Missing target unit or flow property")
    graph = model_graph_from_product_system(system, endpoint, [ref_id])
    # A connected graph alone cannot exclude omitted exchanges. Check visible
    # technosphere inputs and waste outputs of the reference process separately.
    links = {
        (link.exchange.internal_id, link.flow.id)
        for link in system.process_links or []
        if link.process and link.process.id == ref_id and link.exchange and link.flow
    }
    missing = [
        e.internal_id
        for e in process.exchanges or []
        if e.flow
        and not e.is_avoided_product
        and e.internal_id != exchange_id
        and (
            (e.is_input and _flow_type_name(e.flow) == "PRODUCT_FLOW")
            or (not e.is_input and _flow_type_name(e.flow) == "WASTE_FLOW")
        )
        and (e.internal_id, e.flow.id) not in links
    ]
    summary = {
        key: graph[key]
        for key in (
            "status",
            "total_nodes",
            "total_edges",
            "broken_links_total",
            "disconnected_nodes_total",
            "missing_expected_nodes_total",
        )
    }
    summary.update(
        unlinked_reference_exchanges=missing[:20],
        unlinked_reference_count=len(missing),
        unreachable_count=_unreachable(system, ref_id),
    )
    if missing or summary["unreachable_count"]:
        summary["status"] = "broken"
    info = dict(
        endpoint=endpoint,
        database_identity=database_identity(),
        product_system_id=system.id,
        product_system_name=system.name,
        product_system_version=system.version,
        product_system_last_change=system.last_change,
        reference_process_id=ref_id,
        reference_process_name=process.name,
        reference_exchange_id=exchange_id,
        reference_flow_id=ref.flow.id,
        reference_flow_name=ref.flow.name,
        target_amount=system.target_amount,
        unit=unit.name,
        unit_id=unit.id,
        flow_property_id=prop.id,
        graph=summary,
    )
    return system, process, unit, prop, info


def parameters(client, system, context_id):
    """Use exact context, never assume that a process parameter is global."""
    if context_id is None:
        values = client.get_descriptors(o.Parameter) or []
    else:
        if not any(p.id == context_id for p in system.processes or []):
            raise ValueError("Parameter process is outside this product system")
        values = client.get_parameters(o.Process, context_id) or []
    return values


def baseline_overrides(system) -> list:
    sets = [s for s in system.parameter_sets or [] if s.is_baseline]
    if len(sets) > 1:
        raise ValueError("Ambiguous system baseline")
    return list(sets[0].parameters or []) if sets else []


def inspect_system(
    host: str,
    port: int,
    product_system_id: str,
    impact_method_id: str | None,
    context_id: str | None,
    scope: Literal["process", "global"],
    offset: int,
    limit: int,
):
    if (
        type(offset) is not int
        or offset < 0
        or type(limit) is not int
        or not 1 <= limit <= 30
        or scope not in ("process", "global")
        or (scope == "global" and context_id is not None)
    ):
        raise ValueError("Invalid parameter scope or page")
    client = create_ipc_client(host, port)
    try:
        system, process, _, _, info = load_model(
            client, build_endpoint(host, port), product_system_id
        )
        method = (
            exact(client, o.ImpactMethod, impact_method_id)
            if impact_method_id is not None
            else None
        )
        categories = method.impact_categories or [] if method else []
        context = (context_id or process.id) if scope == "process" else None
        definitions = parameters(client, system, context)
        overrides = {
            p.name: p
            for p in baseline_overrides(system)
            if getattr(p.context, "id", None) == context
        }
        result = []
        for p in definitions[offset : offset + limit]:
            if context is None:
                if not isinstance(p, o.Ref) or not isinstance(p.id, str):
                    raise ValueError("Parameter requires an exact UUID")
                p = exact(client, o.Parameter, p.id)
            if not isinstance(p, o.Parameter):
                raise ValueError("Expected a parameter definition")
            effective = overrides.get(p.name, p)
            result.append(
                dict(
                    name=p.name,
                    context_id=context,
                    baseline=effective.value,
                    is_input=p.is_input_parameter,
                    protected=bool(getattr(effective, "is_protected", False)),
                )
            )
        return dict(
            ok=True,
            **info,
            impact_method_id=impact_method_id,
            scope=scope,
            parameters=result,
            parameter_count=len(definitions),
            impact_count=len(categories),
            impact_categories=[
                dict(impact_id=i.id, name=i.name, unit=i.ref_unit)
                for i in categories[offset : offset + limit]
            ],
            next_offset=offset + limit
            if offset + limit < max(len(categories), len(definitions))
            else None,
        )
    finally:
        close_ipc_client(client)


def create_system(host: str, port: int, reference_process_id: str):
    """Authorized create-only operation. Never update/delete or retry an uncertain call."""
    if (
        not reference_process_id
        or os.environ.get("HARNESS_CREATE_SYSTEM_PROCESS") != reference_process_id
    ):
        raise PermissionError("当前角色无权限。")
    folder = directory()
    if prior_uncertain_marker(host, port):
        raise ValueError("先核查上一次 IPC 操作，禁止自动重复创建。")
    client = create_ipc_client(host, port)
    try:
        process = exact(client, o.Process, reference_process_id)
        prepared = prepare_system(
            client, process, reference(client, process), locked_category()
        )
        require_new(client, prepared)
        config = o.LinkingConfig(
            prefer_unit_processes=True,
            provider_linking=o.ProviderLinking.PREFER_DEFAULTS,
        )
        # Persist intent BEFORE the RPC. Even a lost response cannot permit a
        # second create in this run. Recovery is a human readback, never a retry.
        intent = folder / ("create-" + str(UUID(reference_process_id)) + ".json")
        start = {
            "endpoint": build_endpoint(host, port),
            "reference_process_id": process.id,
            "product_system_id": prepared.id,
            "category": prepared.category,
            "started_at": utc_now(),
        }
        try:
            with intent.open("x", encoding="utf8") as journal:
                json.dump(start, journal)
        except FileExistsError:
            raise ValueError("本轮已尝试创建，请核对产品系统。") from None
        try:
            with ipc_read_scope(product_system_read_sec()):
                created = client.put(prepared)
            system_id = getattr(created, "id", None)
            if (
                not isinstance(system_id, str)
                or not system_id
                or system_id != prepared.id
            ):
                raise ValueError("No system ID")
        except Exception as exc:
            raise RuntimeError("创建结果未知。请在 openLCA 查询，禁止重试。") from exc
        try:
            with intent.with_suffix(".created").open("x", encoding="utf8") as journal:
                json.dump({"product_system_id": system_id}, journal)
            actual, _, _, _, info = load_model(client, start["endpoint"], system_id)
            verify_system(prepared, actual)
            if (
                info["reference_process_id"] != reference_process_id
                or info["graph"]["status"] != "success"
            ):
                raise ValueError(
                    "Generated model did not pass graph or reference checks"
                )
            return save(
                folder,
                dict(
                    operation="create_system",
                    **info,
                    started_at=start["started_at"],
                    ended_at=utc_now(),
                    linking=config.to_dict(),
                ),
            )
        except Exception as exc:
            raise RuntimeError(
                f"已创建 {system_id}，但回读或归档失败。请核查，禁止重试。"
            ) from exc
    finally:
        close_ipc_client(client)
