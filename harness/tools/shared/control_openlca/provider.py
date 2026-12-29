"""Read a provider's quantitative reference and publish a run-local evidence record."""

from __future__ import annotations

import functools
import json
import math
import os
import re
import secrets
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import olca_schema as olca

from .connection import close_ipc_client, create_ipc_client
from .readonly import (
    _flow_type_name,
    _is_provider_exchange,
    _validate_identifier,
    category_project_scope,
    database_identity,
)

# Dimensional hints only. A direct input may belong to a different leg, or
# freight may be embedded in an upstream supplier that is never scanned here.
_FREIGHT = re.compile(r"(?:(?:kg|t)(?:km|m)|(?:km|m)(?:kg|t))")
_SAMPLE = 12


def _text(value: Any, limit: int = 240) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    return value[:limit]


def _finite(value: Any) -> bool:
    return type(value) in (int, float) and math.isfinite(value)


def _transport_inputs(exchanges: list) -> dict:
    """Summarise direct mass-distance inputs without matching product names."""
    seen = unknown = hits = 0
    items = []
    for ex in exchanges:
        if ex.is_input is not True or ex.is_quantitative_reference:
            continue
        seen += 1
        unit = getattr(ex.unit, "name", None)
        if not unit:
            unknown += 1
            continue
        if not _FREIGHT.fullmatch(re.sub(r"[\s·⋅*×.]", "", unit)):
            continue
        hits += 1
        if len(items) < _SAMPLE:
            items.append(
                {
                    "flow_id": getattr(ex.flow, "id", None),
                    "flow_name": _text(getattr(ex.flow, "name", None), 160),
                    "amount": ex.amount if _finite(ex.amount) else None,
                    "unit": unit,
                    "description": _text(ex.description, 140),
                }
            )
    return {
        "scope": "direct mass-distance inputs only; verify which legs they cover",
        "status": "detected" if hits else "unknown" if unknown else "none_detected",
        "count": hits if hits or not unknown else None,
        "input_count": seen,
        "unknown_units": unknown,
        "items": items,
        "truncated": hits > len(items),
    }


def inspect_provider(
    host: str, port: int, process_id: str, flow_id: str, target_category: str
) -> dict[str, Any]:
    """Require one actual reference exchange. Never infer the basis from kg or a name."""
    _validate_identifier("process_id", process_id)
    _validate_identifier("flow_id", flow_id)
    client = create_ipc_client(host, port)
    try:
        process = client.get(olca.Process, process_id)
        flow = client.get(olca.Flow, flow_id)
    finally:
        close_ipc_client(client)

    pair = {"process_id": process_id, "flow_id": flow_id}

    def fail(reason: str) -> dict[str, Any]:
        return {**pair, "ok": False, "error": reason}

    if not process or process.id != process_id or not flow or flow.id != flow_id:
        return fail("Process or Flow could not be verified by ID")
    flow_type = _flow_type_name(flow)
    if flow_type not in ("PRODUCT_FLOW", "WASTE_FLOW"):
        return fail("Unknown or ineligible provider flow type")
    exchanges = list(process.exchanges or [])
    refs = [ex for ex in exchanges if ex.is_quantitative_reference is True]
    if len(refs) != 1:
        return fail("Expected one quantitative reference")
    ref = refs[0]
    if (
        getattr(ref.flow, "id", None) != flow_id
        or not _is_provider_exchange(ref, flow_type)
        or _flow_type_name(ref.flow) not in (None, flow_type)
    ):
        return fail("Flow is not the process's supplying or treatment reference")
    unit = getattr(ref.unit, "name", None)
    if (
        not isinstance(unit, str)
        or not unit.strip()
        or ref.amount is None
        or not _finite(ref.amount)
        or ref.amount <= 0
    ):
        return fail(
            "A reference unit and positive finite reference amount are required"
        )

    doc = process.process_documentation
    loc = process.location
    result = {
        **pair,
        "ok": True,
        "queried_at": datetime.now(UTC).isoformat(),
        "database_identity": database_identity(),
        "project_scope": category_project_scope(process.category, target_category),
        "process_name": _text(process.name, 512),
        "process_type": getattr(process.process_type, "value", None),
        "process_library": process.library,
        "process_version": process.version,
        "flow_name": _text(flow.name, 512),
        "flow_type": flow_type,
        "flow_library": flow.library,
        "flow_version": flow.version,
        "location": {"id": loc.id, "name": loc.name} if loc else None,
        "period": {
            "valid_from": getattr(doc, "valid_from", None),
            "valid_until": getattr(doc, "valid_until", None),
            "time_description": _text(getattr(doc, "time_description", None), 320),
        },
        "reference_amount": ref.amount,
        "reference_formula": _text(ref.amount_formula),
        "unit": unit,
        "unit_id": getattr(ref.unit, "id", None),
        "flow_property": getattr(ref.flow_property, "name", None),
        "provider_direction": "input" if ref.is_input else "output",
        "transport_inputs": _transport_inputs(exchanges),
    }
    for key, value, size in (
        ("flow_description", flow.description, 4096),
        ("process_description", process.description, 1800),
        ("reference_description", ref.description, 650),
        ("technology_description", getattr(doc, "technology_description", None), 650),
    ):
        result[key] = _text(value, size)
        result[key + "_truncated"] = bool(value and len(value) > size)
    return result


def with_receipt(function):
    """Persist after the IPC wrapper adds lock and budget data. No model path arguments."""

    @functools.wraps(function)
    def wrapped(*args, **kwargs):
        result = function(*args, **kwargs)
        raw = os.environ.get("HARNESS_PROVIDER_DIR")
        if raw is None or result.get("ok") is not True:
            return result
        folder = Path(raw)
        if (
            not folder.is_absolute()
            or folder.resolve() != folder
            or not folder.is_dir()
        ):
            raise ValueError("Invalid provider receipt directory")
        key = "provider_" + secrets.token_hex(12)
        record = {"provider_receipt_id": key, **result}
        payload = json.dumps(record, ensure_ascii=False, allow_nan=False).encode()
        try:
            tmp = tempfile.NamedTemporaryFile(dir=folder, delete=False)
            try:
                with tmp:
                    tmp.write(payload)
                # Atomic, no replacement even in case of an ID collision.
                os.link(tmp.name, folder / (key + ".json"))
            finally:
                Path(tmp.name).unlink(missing_ok=True)
        except OSError:
            raise ValueError("Unable to persist provider receipt") from None
        return record

    return wrapped
