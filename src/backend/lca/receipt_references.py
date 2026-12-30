"""Preserve cited work without treating prose as an adopted result."""

from __future__ import annotations

import json
import re
from pathlib import Path

from . import calculations
from .storage import Project

_CITATION = re.compile(
    r"(?<![A-Za-z0-9_])(?:provider|calc)_[0-9a-f]{24}(?![A-Za-z0-9_])"
)
_QUOTED = {"raw", "quote", "basis_quote", "scope_quote"}


def citations(value, *, skip_context=False):
    """Only complete identifiers in output values, never files or quoted readings."""
    pending = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, str):
            yield from _CITATION.findall(item)
        elif isinstance(item, dict):
            pending.extend(
                child
                for field, child in item.items()
                if field not in _QUOTED and not (skip_context and field == "context")
            )
        elif isinstance(item, list):
            pending.extend(item)


def resolve(folder: Path, keys: set[str], adopted: dict) -> tuple[dict, dict]:
    """Check local receipts and exact operand links in dependency order."""
    verified = {}
    errors = {}
    pending: list[tuple[str, dict | None]] = [
        (key, None) for key in sorted(keys - adopted.keys())
    ]
    while pending:
        key, record = pending.pop()
        if record is None:
            if key in adopted or key in verified or key in errors:
                continue
            try:
                record = calculations.read_record(folder, key, verify_precision=True)
                json.dumps(record, ensure_ascii=False, allow_nan=False).encode()
            except (ValueError, KeyError, TypeError, OSError, RecursionError):
                errors[key] = "unavailable"
                continue
            # While the parent is open a back edge cannot validate. A broken
            # chain is never published as an independently verified result.
            errors[key] = "invalid_dependency"
            pending.append((key, record))
            for item in record["inputs"]:
                upstream = item.get("calculation_id")
                if isinstance(upstream, str) and re.fullmatch(
                    r"calc_[0-9a-f]{24}", upstream
                ):
                    pending.append((upstream, None))
            continue
        for item in record["inputs"]:
            if "calculation_id" not in item:
                continue
            upstream = item["calculation_id"]
            if not isinstance(upstream, str):
                break
            source = adopted.get(upstream) or verified.get(upstream)
            if source is None or not calculations.matches_operand(item, source):
                break
        else:
            verified[key] = record
            del errors[key]
    if errors:
        # A malformed parent must not pull otherwise uncited work into the ZIP.
        retained = {}
        keep = list(keys & verified.keys())
        while keep:
            key = keep.pop()
            if key in verified and key not in retained:
                retained[key] = verified[key]
                keep.extend(
                    item["calculation_id"]
                    for item in verified[key]["inputs"]
                    if "calculation_id" in item
                )
        verified = retained
    return verified, errors


def attach_supporting(project: Project, data: dict, manifest: dict) -> None:
    """Archive the submitted document and review citations under the writer lock."""
    texts = [data, manifest.get("unreviewed_reason")]
    texts.extend(r["note"] for r in manifest.get("reviews", []))
    adopted = manifest.get("calculations", {})
    keys = {key for key in citations(texts) if key.startswith("calc_")} - adopted.keys()
    if not keys:
        return
    # The execution owner is host-issued. A draft cannot select a project,
    # another run, a path or an externally supplied receipt.
    run = manifest["owner"].split("--", 1)[0]
    supporting, errors = resolve(calculations.directory(project, run), keys, adopted)
    if supporting:
        manifest["supporting_calculations"] = supporting
    if errors:
        manifest["unresolved_calculations"] = errors
