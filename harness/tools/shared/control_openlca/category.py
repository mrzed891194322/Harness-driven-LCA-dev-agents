"""The repository's settings file is the authority for the openLCA write scope."""

from __future__ import annotations

import tomllib
from pathlib import Path

_CONFIG = Path(__file__).resolve().parents[4] / "config.toml"


def _path(value: object) -> str:
    if (
        not isinstance(value, str)
        or not value.isprintable()
        or "\\" in value
        or any(
            not part or part != part.strip() or part in (".", "..")
            for part in value.split("/")
        )
    ):
        raise ValueError("openLCA project_category must be a valid non-root category")
    return value


def locked_category(requested: str = "") -> str:
    """Never fall back to the root, checkout name or a stale environment value."""
    try:
        with _CONFIG.open("rb") as config:
            project = _path(tomllib.load(config)["openlca"]["project_category"])
    except (OSError, KeyError, TypeError, tomllib.TOMLDecodeError) as exc:
        raise ValueError("Missing or invalid [openlca].project_category") from exc
    category = project if requested == "" else _path(requested)
    if category != project and not category.startswith(project + "/"):
        raise ValueError(
            f"target_category {category!r} is outside the project category {project!r}"
        )
    return category


def require_new(client, obj) -> None:
    """openLCA put is an upsert. Check just before sending it, under the IPC lock."""
    if not obj.id or not obj.category or obj.category != locked_category(obj.category):
        raise ValueError("拒绝写入未指定 UUID 或项目分类的对象")
    if client.get(type(obj), obj.id) is not None:
        raise ValueError(f"{type(obj).__name__} ID 已存在，禁止覆盖")


def verify_identity(expected, actual) -> None:
    if (
        type(actual) is not type(expected)
        or actual.id != expected.id
        or actual.name != expected.name
        or actual.category != expected.category
    ):
        raise ValueError(
            f"{type(expected).__name__} UUID、名称或分类回读不符，停止写入"
        )
