"""Sum token fields that are actually numbers.

``"unavailable"``, missing keys, and other non-numbers are counted as unknown.
They are not added as zero, and a partial sum is not a complete total.
"""
from __future__ import annotations

from typing import Any

DEFAULT_TOKEN_KEYS = (
    "input",
    "output",
    "cache_read",
    "cache_write",
    "cache",
    "prompt",
    "completion",
)


def _known_number(value: Any) -> int | float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return value
    if isinstance(value, str):
        text = value.strip()
        if not text or text.lower() == "unavailable":
            return None
        try:
            if any(ch in text for ch in ".eE"):
                return float(text)
            return int(text)
        except ValueError:
            return None
    return None


def aggregate_token_rows(
    rows: list[dict[str, Any]] | None,
    keys: tuple[str, ...] = DEFAULT_TOKEN_KEYS,
) -> dict[str, Any]:
    """Known numeric totals plus unknown counts and coverage.

    ``known`` is ``None`` when no row contributed a number for that field.
    ``complete`` is true only when every row contributed a number.
    """
    items = list(rows or [])
    fields: dict[str, dict[str, Any]] = {}
    for key in keys:
        known_sum: int | float = 0
        known_n = 0
        unknown_n = 0
        saw_known = False
        for row in items:
            tok = row.get("tokens") if isinstance(row, dict) else None
            number = _known_number(tok.get(key)) if isinstance(tok, dict) and key in tok else None
            if number is None:
                unknown_n += 1
                continue
            known_sum += number
            known_n += 1
            saw_known = True
        total_n = known_n + unknown_n
        fields[key] = {
            "known": known_sum if saw_known else None,
            "unknown": unknown_n,
            "observed": known_n,
            "coverage": (known_n / total_n) if total_n else None,
            "complete": total_n > 0 and unknown_n == 0,
        }
    complete = bool(items) and all(field["complete"] for field in fields.values())
    return {"fields": fields, "complete": complete, "rows": len(items)}


def attach_token_rollup(
    result: dict[str, Any],
    rows: list[dict[str, Any]] | None,
    keys: tuple[str, ...] = ("input", "output", "cache_read", "cache_write"),
) -> dict[str, Any]:
    """Replacement for summing ``tokens`` fields that may be ``\"unavailable\"``.

    Means are omitted unless that field is complete. A partial ``known`` sum is
    not divided by the row count.
    """
    agg = aggregate_token_rows(rows, keys=keys)
    means: dict[str, int | float | None] = {}
    for key, field in agg["fields"].items():
        if field["complete"] and field["known"] is not None and agg["rows"]:
            means[key] = field["known"] / agg["rows"]
        else:
            means[key] = None
    result["tokens_total"] = agg
    result["tokens_mean"] = means
    return result
