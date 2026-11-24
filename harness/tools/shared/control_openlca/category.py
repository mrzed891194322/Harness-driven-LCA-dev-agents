"""Host lock 3: the only openLCA category agents and the host may write to."""
from __future__ import annotations

import tomllib
from functools import cache
from pathlib import Path

OPENLCA_PROJECT_CATEGORY = "202606-harness-agent-LCA"
_CONFIG_FILE = Path(__file__).resolve().parents[4] / "config.toml"


def locked_category(requested: str = "") -> str:
    """Return the category to use; reject anything outside the project category."""
    category = (requested or "").strip() or OPENLCA_PROJECT_CATEGORY
    if any(character in category for character in "\r\n\0"):
        raise ValueError("target_category contains invalid characters")
    if category != OPENLCA_PROJECT_CATEGORY and not category.startswith(OPENLCA_PROJECT_CATEGORY + "/"):
        raise ValueError(
            f"target_category {category!r} is outside the project category {OPENLCA_PROJECT_CATEGORY!r}"
        )
    return category


@cache
def configured_database_name() -> str | None:
    """Optional active database label from repo config.toml (offline archive, not IPC discovery)."""
    with _CONFIG_FILE.open("rb") as stream:
        name = tomllib.load(stream).get("openlca", {}).get("database_name")
    if name is None:
        return None
    if not isinstance(name, str):
        raise ValueError("openlca.database_name must be a string")
    text = name.strip()
    return text or None
