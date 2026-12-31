"""Parent-version revision notes. Agents decide how to edit; this module only records requests."""

from __future__ import annotations

import hashlib
from copy import deepcopy

from .contracts import id_field, indexed_rows
from .storage import Project, load_json, safe_id

KIND = "revision_notes"
NAME = "条目-用户意见.md"
PROMPT_PREFIX = "条目修订说明："
REVISABLE = {"foreground", "model"}


def is_generated(info: dict) -> bool:
    return info.get("kind") == KIND


def generated(info: dict) -> bool:
    from .annotations import is_generated as annotations_generated

    return annotations_generated(info) or is_generated(info)


def parent_manifest(p: Project, key: str, version: str) -> dict:
    folder = f"history/{safe_id(key)}/{safe_id(version)}"
    try:
        manifest = load_json(p._file(f"{folder}/manifest.json"))
        data = p.version(key, version)
    except FileNotFoundError:
        raise ValueError("找不到可用的父版。请确认项目、节点和正式版本。") from None
    if (
        manifest.get("version") != version
        or manifest.get("key") != key
        or not manifest.get("accepted")
        or manifest.get("checkpoint")
    ):
        raise ValueError("父版记录不完整。请另选正式版本。")
    return {"data": data, "manifest": manifest}


def item_rows(data: dict, schema: dict) -> list[dict]:
    name = id_field(schema)
    rows = []
    for row in indexed_rows(data, schema):
        if not isinstance(row, dict):
            continue
        item_id = row.get(name)
        if not isinstance(item_id, str) or not item_id.strip():
            continue
        refs = []
        choices = []
        for trace in row.get("trace") or []:
            ref = trace.get("ref") if isinstance(trace, dict) else None
            if isinstance(ref, str) and ref.strip():
                if trace.get("origin") != "tool":
                    refs.append(ref)
                if eid := trace.get("evidence_id"):
                    raw = trace.get("raw", {})
                    choices.append(
                        {
                            "id": eid,
                            "ref": ref,
                            "value": raw.get("value"),
                            "unit": raw.get("unit"),
                        }
                    )
        quantity = row.get("quantity")
        unit = row.get("unit")
        rows.append(
            {
                "item_id": item_id,
                "label": str(row.get("flow") or row.get("name") or item_id),
                "quantity": quantity,
                "unit": unit if isinstance(unit, str) else "",
                "refs": list(dict.fromkeys(refs)),
                **(
                    {"choices": choices, "selection": row.get("selection")}
                    if choices
                    else {}
                ),
            }
        )
    return rows


def referenced_sources(parent: dict) -> set[str]:
    """Return source IDs from evidence fields only, without opening unselected files."""

    def walk(value, field=""):
        if isinstance(value, dict):
            for key, child in value.items():
                yield from walk(child, key)
        elif isinstance(value, list):
            for child in value:
                yield from walk(child, field)
        elif isinstance(value, str) and field in ("ref", "evidence") and "#" in value:
            yield value.partition("#")[0]

    return set(walk(parent["data"])) | set(walk(parent_receipts(parent["manifest"])))


def editable_model(data: dict, fields: dict) -> dict:
    """Restore study inputs only. Previous database objects may no longer exist."""
    from .mapping_actions import _sync_gaps
    from .model_contract import RESULT_FIELDS

    draft = deepcopy({k: v for k, v in data.items() if k not in RESULT_FIELDS})
    draft["context"] = {**fields, "database_status": "unknown"}
    rows = draft["data"]["items"]
    for row in rows:
        for key in ("selected", "conversion", "adoption"):
            row.pop(key, None)
        row["candidates"] = []
        row["trace"] = [
            t
            for t in row["trace"]
            if t["origin"] != "tool" and "conversion.quantity" not in t["fields"]
        ]
        if row["state"] in ("matched", "proxy", "unmatched"):
            row.update(state="pending", reason="请按本轮数据库核对供方")
    _sync_gaps(draft, rows, {})
    if draft["gaps"] and rows:
        draft["coverage"] = "partial"
    return draft


def _model_hints(data: dict) -> list[str]:
    groups = {}
    for row in data["data"]["items"]:
        for candidate in row["candidates"]:
            if candidate["id"] == row.get("selected"):
                key = (
                    candidate["id"],
                    candidate["name"],
                    candidate.get("flow_id", ""),
                    row["state"],
                    row["unit"],
                    row.get("exchange", "external"),
                )
                groups.setdefault(key, []).append(row["id"])
    lines = [
        "## 建模修订",
        "",
        "已载入工序、连接、用量与原始依据。修改用量用 mapping.record，沿用行 ID 并传 replace=true。",
        "下列旧供方只供定位。用 openlca.inspect_provider 核对当前过程和参考流。计量和边界一致的多行可用 mapping.select 的 ids 一起选定。核对后新建模型。",
        "",
    ]
    for (pid, name, flow_id, state, unit, kind), ids in groups.items():
        lines.append(
            f"- {', '.join(ids)} · {state} · {unit} · {kind} · {name} · process_id={pid} · flow_id={flow_id}"
        )
    return lines + [""]


def _text(value) -> str:
    if value is None:
        return "—"
    return str(value)


def build(
    *,
    project_id: str,
    output: str,
    base: str,
    data: dict,
    schema: dict,
    revisions: list[dict],
    notes: str,
    source_ids: list[str],
) -> dict:
    catalog = {row["item_id"]: row for row in item_rows(data, schema)}
    lines = [
        "# 条目-用户意见",
        "",
        "本文件记录研究者对父版条目的修改要求。它是任务说明，不是原始研究证据。",
        "按稳定条目 ID 定位，保留用户指定的来源，检查改动涉及的其他用量。不确定时保留缺口。",
        "",
        f"- 项目 ID：`{project_id}`",
        f"- 输出：`{output}`",
        f"- 父版：`{base}`",
        "",
    ]
    if notes.strip():
        lines.extend(["## 整稿说明", "", notes.strip(), ""])
    if source_ids:
        lines.extend(
            [
                "## 本轮资料",
                "",
                *[f"- `{sid}`" for sid in source_ids],
                "",
            ]
        )
    lines.append("## 逐条意见")
    lines.append("")
    if not revisions:
        lines.append("本次没有点名具体条目。请结合整稿说明处理。")
        lines.append("")
    for item in revisions:
        row = catalog[item["item_id"]]
        amount = (
            " ".join(
                part
                for part in (_text(row["quantity"]), row["unit"])
                if part and part != "—"
            )
            or "—"
        )
        refs = "；".join(row["refs"]) if row["refs"] else "—"
        lines.extend(
            [
                f"### `{row['item_id']}`　{row['label']}",
                "",
                f"- 原值：{amount}",
                f"- 原出处：{refs}",
                *[
                    f"- {c['id']} · {c.get('value')} {c.get('unit', '')} · {c['ref']}"
                    for c in row.get("choices", [])
                ],
                *(
                    [
                        f"- 用户指定采用 {item['evidence_id']}。用 schema.correct_item 传 item_id、selected 和 reason。"
                    ]
                    if item.get("evidence_id")
                    else []
                ),
                f"- 用户要求：{item['request'].strip()}",
                "",
            ]
        )
    if data.get("type") == "model@1":
        lines.extend(_model_hints(data))
    content = "\n".join(lines).rstrip() + "\n"
    raw = content.encode("utf-8")
    sha = hashlib.sha256(raw).hexdigest()
    return {
        "id": "revision-notes-" + sha[:24],
        "name": NAME,
        "note": "",
        "size": len(raw),
        "sha256": sha,
        "kind": KIND,
        "content": content,
    }


def instruction(document: dict, grouped: bool = False) -> str:
    if grouped:
        return (
            f'{PROMPT_PREFIX}先用 reader.read(source="{document["id"]}") '
            "阅读条目-用户意见。按文件中的条目 ID 和用户要求自行决定如何修改。"
        )
    return (
        f"{PROMPT_PREFIX}开始修订前，请先阅读 {NAME}（资料 ID `{document['id']}`）。"
        "按其中的稳定条目 ID、原值、原出处和用户要求处理。如何改稿由你决定。"
        "该文件是用户说明，不是原始研究证据。"
    )


def apply_prompts(nodes: list[dict], document: dict | None) -> None:
    for node in nodes:
        for role in node["agents"].values():
            lines = [
                line
                for line in role.get("prompt", "").split("\n")
                if not line.startswith(PROMPT_PREFIX)
            ]
            if document and (
                role.get("controls") is None or "read_source" in role["controls"]
            ):
                lines.append(instruction(document, role.get("grouped")))
            role["prompt"] = "\n".join(lines)


def copy_parent(work: Project, archive: Project, key: str, version: str) -> dict:
    """Copy the selected parent into workspace history so delivery can record changes."""
    parent = parent_manifest(archive, key, version)
    folder = f"history/{safe_id(key)}/{safe_id(version)}"
    atomic = {
        f"{folder}/{safe_id(key)}.json": parent["data"],
        f"{folder}/manifest.json": parent["manifest"],
    }
    work._commit(atomic)
    return parent


def parent_receipts(manifest: dict) -> dict[str, dict]:
    receipts = {}
    for field in ("calculations", "supporting_calculations"):
        block = manifest.get(field) or {}
        if isinstance(block, dict):
            receipts.update(deepcopy(block))
    return receipts
