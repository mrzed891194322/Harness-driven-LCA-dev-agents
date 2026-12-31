"""Small, source-bound edits for the existing model document. Never write the database."""

from __future__ import annotations

from . import mapping_actions
from .cell_evidence import check_cells
from .schema_fields import changes


def options(aliases):
    text = {"type": "string", "pattern": r"\S"}
    base = {
        "id": text,
        "source": {"type": "string", "enum": aliases},
        "line": {"type": "integer", "minimum": 1},
        "value": {"type": "number", "exclusiveMinimum": 0},
        "unit": text,
    }

    def form(hint, **fields):
        return {
            "type": "object",
            "description": hint,
            "properties": {**base, **fields},
            "required": [*base, *fields],
            "additionalProperties": False,
        }

    return {
        "process": form(
            "新增一个工序的本批产出。最终工序传 final=true，同时登记交付基准。",
            product=text,
            final={"type": "boolean"},
        ),
        "transfer": form(
            "厂内交接。provider 为生产工序 ID，process 为接收工序 ID。外购另行登记。",
            provider=text,
            process=text,
        ),
    }


def plan(control, args):
    spec = control.spec
    doc = control.project.read(spec["key"])["data"]
    process = "process" in args
    entry = args["process" if process else "transfer"]
    key = "processes" if process else "links"
    if any(x.get("id") == entry["id"] for x in doc[key]):
        raise ValueError(
            f"编号已存在。修改该行请用 edit(path='/{key}/行下标',fields=...)。"
        )
    observation = {k: entry[k] for k in ("source", "line", "value", "unit")}
    ref = mapping_actions._observation(control, observation, "quantity")["ref"]
    row = dict(id=entry["id"], ref=ref, unit=entry["unit"])
    patch = []
    if process:
        row.update(product=entry["product"], reference_quantity=entry["value"])
        if entry["final"]:
            basis = dict(
                name=row["product"], quantity=entry["value"], unit=row["unit"], ref=ref
            )
            for name, value in (
                ("reference_process_id", row["id"]),
                ("reference_flow", basis),
            ):
                if name in doc and doc[name] != value:
                    raise ValueError("已有其他交付基准，先核对原稿，不能自动覆盖。")
                if name not in doc:
                    patch.extend(changes(spec["schema"], doc, "", {name: value}))
    else:
        processes = {x["id"] for x in doc["processes"]}
        if (
            entry["process"] == entry["provider"]
            or not {entry["process"], entry["provider"]} <= processes
        ):
            raise ValueError(
                "内部交接须引用已登记的两个不同前景工序。外购请用 map_record。"
            )
        row.update(
            kind="internal",
            direction="input",
            process=entry["process"],
            provider=entry["provider"],
            quantity=entry["value"],
        )
    patch.extend(changes(spec["schema"], doc, "/" + key + "/-", row))
    errors = check_cells(
        control.project,
        {"type": "model@1", key: [row], "data": {"items": []}},
        spec["metadata"],
    )
    if errors:
        raise ValueError(errors[0]["message"])
    return patch


def check_fields(control, path, fields):
    """Explain common modelling mistakes before saving an unusable draft."""
    plan = control.spec["metadata"].get("plan_fields", {})
    if (
        path.strip("/") in plan
        or path in {"", "/context", "context"}
        and fields.keys() & plan.keys()
    ):
        raise ValueError(
            "计划已填在 context，无须重写。用 edit(process=...) 记录本批工序产出。"
        )
    links = (
        fields.get("links", [])
        if path == ""
        else [fields]
        if path.lstrip("/").startswith("links")
        else []
    )
    if isinstance(links, list) and any(
        isinstance(link, dict)
        and link.get("kind") == "elementary"
        and "provider" in link
        for link in links
    ):
        raise ValueError(
            "直接环境流不能指定供方。外购品和能源用 map_record，再用 map_select 选供方。"
        )


def inspect_path(spec, args):
    """Normalize inspection aliases without inventing a writable target."""
    key, path = spec["key"], args["path"]
    if path in {key, key + "/"}:
        path = ""
    elif path.startswith(key + "."):
        path = path[len(key) + 1 :]
    if "values" not in args:
        field = path.removeprefix("/").removeprefix("context/").removeprefix("context.")
        fields = spec["schema"]["properties"]["context"]["properties"]
        if field in fields and field != "database_status":
            return path, dict(
                path="/context/" + field,
                field=field,
                readOnly=True,
                writable=False,
                hint="沿用本轮计划。工序产出用 edit(process=...)。",
            )
        if path in ("gaps", "/gaps", "/gaps/-"):
            return path, dict(
                path="/gaps",
                type="array",
                items="string",
                hint="map_summary(gaps=[缺口说明])",
            )
    return path, None


def guard_model(before, after, patch):
    """Only the explicit mapping operations can change an adopted decision."""
    for section in ("processes", "links"):
        prior = before.get(section, [])
        current = after.get(section, [])
        if not isinstance(current, list) or not all(
            isinstance(row, dict) for row in current
        ):
            raise ValueError(f"{section} 请按行填写。")
        # Processes and links are auxiliary arrays, not the x-lca-index.
        # A single explicit removal must confirm the ID at that position.
        expected = [r.get("id") for r in prior]
        if len(patch) == 1 and patch[0]["op"] == "remove":
            for i, key in enumerate(expected):
                if patch[0]["path"] == f"/{section}/{i}":
                    if not key or patch[0].get("value") != {"id": key}:
                        raise ValueError("删除前核对下标，并在 value 中只填该行 id。")
                    expected.pop(i)
                    break
        if [r.get("id") for r in current[: len(expected)]] != expected:
            raise ValueError(f"保留 {section} 已登记编号，请按行修订。")
    current_rows = {r["id"]: r for r in after["data"]["items"]}
    for row in before["data"]["items"]:
        adoption = row.get("adoption")
        if isinstance(adoption, dict) and adoption.get("status") == "ready":
            current = current_rows.get(row["id"])
            if current != row:
                raise ValueError(
                    "已计入的映射行请用 map_defer 暂缓或 map_select 改选。"
                )
