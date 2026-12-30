from __future__ import annotations

import json
import time
from typing import Any

import olca_schema

from .connection import (
    HEALTH_BACKOFF_SECONDS,
    HEALTH_RECONNECTS,
    HEALTH_REQUEST_TIMEOUT,
    build_endpoint,
    close_ipc_client,
    connection_error_kind,
    create_ipc_client,
    probe_ipc,
)

ENTITY_TYPES: dict[str, type] = {
    "Process": olca_schema.Process,
    "Flow": olca_schema.Flow,
    "ProductSystem": olca_schema.ProductSystem,
    "ImpactMethod": olca_schema.ImpactMethod,
    "FlowProperty": olca_schema.FlowProperty,
    "UnitGroup": olca_schema.UnitGroup,
    "Actor": olca_schema.Actor,
    "Source": olca_schema.Source,
    "Project": olca_schema.Project,
    "Location": olca_schema.Location,
    "Currency": olca_schema.Currency,
    "SocialIndicator": olca_schema.SocialIndicator,
}

DEFAULT_QUERY_LIMIT = 50
MAX_QUERY_LIMIT = 200


def category_outside_project(category: str | None, target_category: str) -> bool:
    """True when entity category is empty or outside the project target tree."""
    target = target_category.strip()
    if not target:
        return True
    if category is None or not str(category).strip():
        return True
    normalized = str(category)
    if normalized == target or normalized.startswith(f"{target}/"):
        return False
    return True


def category_project_scope(category: str | None, target_category: str) -> str:
    """'project' (under target category), 'uncategorized' (no category: likely a
    leftover from earlier runs / auto-linking), or 'background' (database data)."""
    if category is None or not str(category).strip():
        return "uncategorized"
    if not category_outside_project(category, target_category):
        return "project"
    return "background"


def _with_outside_project(
    payload: dict[str, Any], target_category: str
) -> dict[str, Any]:
    category = payload.get("category")
    if "category" in payload:
        cat = category if isinstance(category, str) else None
        payload["outside_project"] = category_outside_project(cat, target_category)
        payload["project_scope"] = category_project_scope(cat, target_category)
    return payload


def database_identity() -> dict:
    """The IPC client exposes dataset versions but no verified active database ID."""
    return {
        "status": "unknown",
        "name": None,
        "version": None,
        "system_model": None,
        "reason": "Confirm the active database in openLCA; dataset versions are separate.",
    }


def health_check(host: str, port: int) -> dict[str, Any]:
    """Probe openLCA once, then reconnect three times before returning failure."""
    endpoint = build_endpoint(host, port)
    attempts: list[dict[str, Any]] = []
    total_attempts = HEALTH_RECONNECTS + 1
    for attempt in range(1, total_attempts + 1):
        started = time.monotonic()
        client = None
        try:
            client = probe_ipc(
                host,
                port,
                olca_schema.Currency,
                timeout=HEALTH_REQUEST_TIMEOUT,
            )
            attempts.append(
                {
                    "attempt": attempt,
                    "ok": True,
                    "duration_ms": max(0, round((time.monotonic() - started) * 1000)),
                    "error_kind": None,
                    "error_type": None,
                    "error": None,
                }
            )
            return {
                "ok": True,
                "endpoint": endpoint,
                "database_identity": database_identity(),
                "attempt_count": attempt,
                "reconnect_count": attempt - 1,
                "attempts": attempts,
                "message": (
                    "openLCA IPC Server is reachable and the active database "
                    "answers descriptor queries."
                ),
            }
        except Exception as exc:
            attempts.append(
                {
                    "attempt": attempt,
                    "ok": False,
                    "duration_ms": max(0, round((time.monotonic() - started) * 1000)),
                    "error_kind": connection_error_kind(exc),
                    "error_type": type(exc).__name__,
                    "error": str(exc),
                }
            )
        finally:
            close_ipc_client(client)
        if attempt < total_attempts:
            time.sleep(HEALTH_BACKOFF_SECONDS[attempt - 1])

    last_attempt = attempts[-1]
    return {
        "ok": False,
        "endpoint": endpoint,
        "attempt_count": total_attempts,
        "reconnect_count": HEALTH_RECONNECTS,
        "attempts": attempts,
        "error_kind": last_attempt["error_kind"],
        "error_type": last_attempt["error_type"],
        "error": last_attempt["error"],
        "diagnostics": [
            "Confirm that the openLCA desktop application is running.",
            f"Confirm that Tools > Developer Tools > IPC Server is enabled on port {port}.",
            "Confirm that the endpoint is reachable from the MCP server process.",
        ],
    }


def query_descriptors(
    host: str,
    port: int,
    entity_type: str,
    search: str = "",
    limit: int = DEFAULT_QUERY_LIMIT,
    offset: int = 0,
    target_category: str = "",
    location: str = "",
    *,
    compact: bool = False,
) -> dict[str, Any]:
    """Filter names and optional exact location codes before paging."""
    model_type = _validate_query(entity_type, search, limit, offset)
    if not isinstance(location, str):
        raise ValueError("location must be a string")
    endpoint = build_endpoint(host, port)
    client = None
    try:
        client = create_ipc_client(host, port)
        descriptors = list(client.get_descriptors(model_type) or [])
    except Exception as exc:
        raise RuntimeError(
            f"Failed to query {entity_type} descriptors from {endpoint}: {exc}"
        ) from exc
    finally:
        close_ipc_client(client)

    search_text = search.strip()
    search_key = search_text.casefold()
    by_name = [
        descriptor
        for descriptor in descriptors
        if search_key in str(getattr(descriptor, "name", "") or "").casefold()
    ]
    location = location.strip()
    key = location.casefold()
    matches = by_name
    if key:
        matches = [
            d
            for d in by_name
            if str(getattr(d, "location", "") or "").strip().casefold() == key
        ]
    category_scope = target_category.strip()
    items = []
    # Pi truncates large tool responses mid-JSON. Return complete candidates
    # and use the actual number returned as the next cursor, even for limit=200.
    remaining = 4000
    for descriptor in matches[offset : offset + limit]:
        item = _with_outside_project(
            _descriptor_to_dict(entity_type, descriptor), category_scope
        )
        if compact:
            description = item["description"] or ""
            if len(description) > 200:
                item["description"] = description[:200]
                item["description_truncated"] = True
            remaining -= len(json.dumps(item, ensure_ascii=False, indent=2).encode())
            if items and remaining < 0:
                break
        items.append(item)
    next_offset = offset + len(items)
    has_more = next_offset < len(matches)
    result = {
        "ok": True,
        "endpoint": endpoint,
        "entity_type": entity_type,
        "target_category": category_scope or None,
        "search": search_text,
        "total_descriptors": len(descriptors),
        "total_matches": len(matches),
        "offset": offset,
        "limit": limit,
        "returned": len(items),
        "has_more": has_more,
        "next_offset": next_offset if has_more else None,
        "items": items,
    }
    if location:
        result["location"] = location
        result["name_matches"] = len(by_name)
    if compact:
        if not by_name:
            result["tips"] = "未匹配名称，改用库内原文的短词查找。"
        elif location and not matches:
            result["hint"] = "名称匹配，location 不符或缺失。"
            result["tips"] = "省略 location，确认地区码后再筛选。"
        elif not items:
            result["tips"] = "已超出结果范围，重新查找时省略 offset。"
        elif has_more:
            result["hint"] = (
                f"可用 location 筛选地区，或保持查询条件并传 offset={next_offset} 续页。"
            )
    return result


def get_process_details(
    host: str,
    port: int,
    process_id: str,
    target_category: str = "",
) -> dict[str, Any]:
    """Return the location and quantitative reference for one Process UUID."""
    _validate_identifier("process_id", process_id)
    endpoint = build_endpoint(host, port)
    client = None
    try:
        client = create_ipc_client(host, port)
        process = client.get(olca_schema.Process, process_id)
    except Exception as exc:
        raise RuntimeError(
            f"Failed to read Process {process_id} from {endpoint}: {exc}"
        ) from exc
    finally:
        close_ipc_client(client)

    process_payload = (
        _with_outside_project(_process_to_dict(process), target_category.strip())
        if process is not None
        else None
    )
    return {
        "ok": True,
        "endpoint": endpoint,
        "process_id": process_id,
        "target_category": target_category.strip() or None,
        "found": process is not None,
        "process": process_payload,
    }


def query_descriptors_batch(
    host,
    port,
    entity_type,
    searches,
    limit=20,
    offset=0,
    target_category: str = "",
):
    if not isinstance(searches, list) or not 1 <= len(searches) <= 50:
        raise ValueError("searches must contain 1..50 strings")
    model_type = _validate_query(entity_type, "", limit, offset)
    if any(not isinstance(s, str) for s in searches):
        raise ValueError("searches must contain strings")
    client = create_ipc_client(host, port)
    try:
        descriptors = list(client.get_descriptors(model_type) or [])
        queries = []
        for search in searches:
            matches = [
                d
                for d in descriptors
                if search.strip().casefold()
                in str(getattr(d, "name", "") or "").casefold()
            ]
            page = matches[offset : offset + limit]
            category_scope = target_category.strip()
            queries.append(
                {
                    "search": search,
                    "total_matches": len(matches),
                    "items": [
                        _with_outside_project(
                            _descriptor_to_dict(entity_type, d), category_scope
                        )
                        for d in page
                    ],
                    "has_more": offset + len(page) < len(matches),
                    "next_offset": offset + len(page)
                    if offset + len(page) < len(matches)
                    else None,
                }
            )
        return {
            "ok": True,
            "target_category": target_category.strip() or None,
            "queries": queries,
            "counts": {"descriptor_scans": 1, "queries": len(queries)},
        }
    finally:
        close_ipc_client(client)


_KNOWN_FLOW_TYPES = {"PRODUCT_FLOW", "WASTE_FLOW", "ELEMENTARY_FLOW"}


def _flow_type_name(flow_obj: Any) -> str | None:
    """Normalize openLCA FlowType from a dict, Flow, or FlowRef."""
    if flow_obj is None:
        return None
    raw = (
        flow_obj.get("flowType") or flow_obj.get("flow_type")
        if isinstance(flow_obj, dict)
        else getattr(flow_obj, "flow_type", None) or getattr(flow_obj, "flowType", None)
    )
    if raw is None:
        return None
    text = str(getattr(raw, "value", raw)).strip().upper()
    return text if text in _KNOWN_FLOW_TYPES else None


def _is_provider_exchange(exchange: Any, flow_type: str | None = None) -> bool:
    """Mirror openLCA Exchanges.isProviderFlow: product output or waste input."""
    if getattr(exchange, "is_avoided_product", None) is True:
        return False
    ftype = flow_type or _flow_type_name(getattr(exchange, "flow", None))
    is_in = getattr(exchange, "is_input", None)
    if ftype == "ELEMENTARY_FLOW":
        return False
    if ftype == "WASTE_FLOW":
        return is_in is True
    return is_in is not True


def _resolve_flow_type(
    client: Any | None,
    flow_id: str,
    provider: Any | None = None,
    *,
    fallback_flow_type: str | None = None,
    flow_type_cache: dict[str, str | None] | None = None,
) -> str | None:
    """Resolve FlowType from provider exchange refs, LCI fallback, or DB Flow."""
    if flow_type_cache is not None and flow_id in flow_type_cache:
        return flow_type_cache[flow_id]
    resolved: str | None = None
    if provider is not None:
        for exchange in list(getattr(provider, "exchanges", None) or []):
            ex_flow = getattr(exchange, "flow", None)
            if getattr(ex_flow, "id", None) != flow_id:
                continue
            resolved = _flow_type_name(ex_flow)
            if resolved:
                break
    if resolved is None and fallback_flow_type in _KNOWN_FLOW_TYPES:
        resolved = fallback_flow_type
    if resolved is None and client is not None:
        try:
            flow_entity = client.get(olca_schema.Flow, flow_id)
        except Exception:
            flow_entity = None
        resolved = _flow_type_name(flow_entity)
    if flow_type_cache is not None:
        flow_type_cache[flow_id] = resolved
    return resolved


# Shared with importer._provider_checks (preflight); defined here to avoid an import cycle.
def _provider_output_unit(
    provider: Any,
    flow_id: str,
    *,
    flow_type: str | None = None,
) -> dict[str, Any] | None:
    first_match: dict[str, Any] | None = None
    for exchange in list(getattr(provider, "exchanges", None) or []):
        if getattr(getattr(exchange, "flow", None), "id", None) != flow_id:
            continue
        if not _is_provider_exchange(exchange, flow_type):
            continue
        unit = getattr(exchange, "unit", None)
        prop = getattr(exchange, "flow_property", None)
        record = {
            "id": getattr(unit, "id", None),
            "name": getattr(unit, "name", None),
            "flow_property": getattr(prop, "name", None),
        }
        if getattr(exchange, "is_quantitative_reference", None) is True:
            return record
        if first_match is None:
            first_match = record
    return first_match


def validate_providers_batch(host, port, requirements, target_category: str = ""):
    if not isinstance(requirements, list) or not 1 <= len(requirements) <= 200:
        raise ValueError("requirements must contain 1..200 process/flow pairs")
    client = create_ipc_client(host, port)
    cache = {}
    flow_type_cache: dict[str, str | None] = {}
    checks, errors = [], []
    try:
        for item in requirements:
            process_id, flow_id = item["process_id"], item["flow_id"]
            _validate_identifier("process_id", process_id)
            flow_id = _validate_identifier("flow_id", flow_id)
            if process_id not in cache:
                cache[process_id] = client.get(olca_schema.Process, process_id)
            process = cache[process_id]
            location = _reference_to_dict(getattr(process, "location", None))
            flow_type = _resolve_flow_type(
                client,
                flow_id,
                process,
                flow_type_cache=flow_type_cache,
            )
            provider_flows = {
                getattr(getattr(e, "flow", None), "id", None)
                for e in (getattr(process, "exchanges", None) or [])
                if _is_provider_exchange(
                    e,
                    flow_type
                    if getattr(getattr(e, "flow", None), "id", None) == flow_id
                    else None,
                )
            }
            matched = (
                process is not None
                and flow_type != "ELEMENTARY_FLOW"
                and flow_id in provider_flows
            )
            expected = str(item.get("expected_geography") or "").casefold()
            process_payload = (
                _with_outside_project(
                    _process_to_dict(process), target_category.strip()
                )
                if process is not None
                else None
            )
            check = {
                "process_id": process_id,
                "flow_id": flow_id,
                "flow_type": flow_type,
                "provider_direction": (
                    "input" if flow_type == "WASTE_FLOW" else "output"
                ),
                "exists": process is not None,
                "output_flow_match": matched,
                # Reference unit of the provider's supplied/accepted flow:
                # exchange_unit_groups reads it from this formal evidence.
                "provider_unit": (
                    _provider_output_unit(process, flow_id, flow_type=flow_type)
                    if matched
                    else None
                ),
                "location": location,
                "geography_match": not expected
                or expected in {str(v).casefold() for v in (location or {}).values()},
                "process": process_payload,
                "outside_project": (
                    process_payload.get("outside_project")
                    if process_payload is not None
                    else None
                ),
                "project_scope": (
                    process_payload.get("project_scope")
                    if process_payload is not None
                    else None
                ),
            }
            checks.append(check)
            if not check["exists"]:
                errors.append(f"provider {process_id} does not supply {flow_id}")
            elif flow_type == "ELEMENTARY_FLOW":
                errors.append(
                    f"elementary flow {flow_id} cannot reference provider {process_id}"
                )
            elif not check["output_flow_match"]:
                if flow_type == "WASTE_FLOW":
                    errors.append(
                        f"provider {process_id} does not accept waste flow {flow_id} as input"
                    )
                else:
                    errors.append(f"provider {process_id} does not supply {flow_id}")
        return {
            "ok": not errors,
            "target_category": target_category.strip() or None,
            "checks": checks,
            "errors": errors,
            "counts": {"process_reads": len(cache), "pairs": len(checks)},
        }
    finally:
        close_ipc_client(client)


def get_flow_providers(
    host: str,
    port: int,
    flow_id: str,
    location: str = "",
    limit: int = DEFAULT_QUERY_LIMIT,
    offset: int = 0,
    target_category: str = "",
) -> dict[str, Any]:
    """Return compact provider references for one exact Flow UUID."""
    _validate_identifier("flow_id", flow_id)
    _validate_pagination(limit, offset)
    if not isinstance(location, str):
        raise ValueError("location must be a string")

    endpoint = build_endpoint(host, port)
    client = None
    try:
        client = create_ipc_client(host, port)
        flow = client.get(olca_schema.Flow, flow_id)
        tech_flows = list(client.get_providers(flow) or []) if flow is not None else []
    except Exception as exc:
        raise RuntimeError(
            f"Failed to query providers for Flow {flow_id} from {endpoint}: {exc}"
        ) from exc
    finally:
        close_ipc_client(client)

    location_text = location.strip()
    location_key = location_text.casefold()
    providers = sorted(
        (
            _tech_flow_to_dict(tech_flow)
            for tech_flow in tech_flows
            if getattr(tech_flow, "provider", None) is not None
        ),
        key=lambda item: (
            str(item["provider_name"] or "").casefold(),
            str(item["provider_id"] or ""),
        ),
    )
    matches = [
        provider
        for provider in providers
        if not location_key
        or location_key in str(provider["provider_location"] or "").casefold()
    ]
    category_scope = target_category.strip()
    page = [
        {
            **provider,
            "outside_project": category_outside_project(
                provider.get("provider_category"), category_scope
            ),
            "project_scope": category_project_scope(
                provider.get("provider_category"), category_scope
            ),
        }
        for provider in matches[offset : offset + limit]
    ]
    next_offset = offset + len(page)
    has_more = next_offset < len(matches)
    return {
        "ok": True,
        "endpoint": endpoint,
        "flow_id": flow_id,
        "target_category": category_scope or None,
        "flow_found": flow is not None,
        "location": location_text,
        "total_providers": len(providers),
        "total_matches": len(matches),
        "offset": offset,
        "limit": limit,
        "returned": len(page),
        "has_more": has_more,
        "next_offset": next_offset if has_more else None,
        "items": page,
    }


def _validate_query(entity_type: str, search: str, limit: int, offset: int) -> type:
    if entity_type not in ENTITY_TYPES:
        available = ", ".join(ENTITY_TYPES)
        raise ValueError(
            f"Unsupported entity_type {entity_type!r}; available: {available}"
        )
    if not isinstance(search, str):
        raise ValueError("search must be a string")
    _validate_pagination(limit, offset)
    return ENTITY_TYPES[entity_type]


def _validate_identifier(name: str, value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string")
    return value


def _validate_pagination(limit: int, offset: int) -> None:
    if (
        isinstance(limit, bool)
        or not isinstance(limit, int)
        or not 1 <= limit <= MAX_QUERY_LIMIT
    ):
        raise ValueError(f"limit must be an integer between 1 and {MAX_QUERY_LIMIT}")
    if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
        raise ValueError("offset must be a non-negative integer")


def _descriptor_to_dict(entity_type: str, descriptor: object) -> dict[str, Any]:
    return {
        "entity_type": entity_type,
        "id": getattr(descriptor, "id", None),
        "name": getattr(descriptor, "name", None),
        "description": getattr(descriptor, "description", None),
        "category": getattr(descriptor, "category", None),
        "location": getattr(descriptor, "location", None),
        "ref_unit": getattr(descriptor, "ref_unit", None),
    }


def _tech_flow_to_dict(tech_flow: object) -> dict[str, Any]:
    provider = getattr(tech_flow, "provider", None)
    flow = getattr(tech_flow, "flow", None)
    return {
        "provider_id": getattr(provider, "id", None),
        "provider_name": getattr(provider, "name", None),
        "provider_category": getattr(provider, "category", None),
        "provider_location": getattr(provider, "location", None),
        "flow_id": getattr(flow, "id", None),
        "flow_name": getattr(flow, "name", None),
        "flow_ref_unit": getattr(flow, "ref_unit", None),
    }


def _process_to_dict(process: object) -> dict[str, Any]:
    quantitative_references = []
    for exchange in list(getattr(process, "exchanges", None) or []):
        if getattr(exchange, "is_quantitative_reference", None) is not True:
            continue
        quantitative_references.append(
            {
                "flow": _reference_to_dict(getattr(exchange, "flow", None)),
                "amount": getattr(exchange, "amount", None),
                "unit": _reference_to_dict(getattr(exchange, "unit", None)),
                "flow_property": _reference_to_dict(
                    getattr(exchange, "flow_property", None)
                ),
                "is_input": getattr(exchange, "is_input", None),
            }
        )
    return {
        "id": getattr(process, "id", None),
        "name": getattr(process, "name", None),
        "category": getattr(process, "category", None),
        "location": _reference_to_dict(getattr(process, "location", None)),
        "quantitative_references": quantitative_references,
    }


def _reference_to_dict(reference: object | None) -> dict[str, Any] | None:
    if reference is None:
        return None
    return {
        "id": getattr(reference, "id", None),
        "name": getattr(reference, "name", None),
        "category": getattr(reference, "category", None),
        "location": getattr(reference, "location", None),
        "ref_unit": getattr(reference, "ref_unit", None),
    }
