"""Parent-version revision notes. Agents decide how to edit; this module only records requests."""

from __future__ import annotations

import hashlib
from copy import deepcopy

from .contracts import id_field, indexed_rows
from .storage import Project, load_json, safe_id

KIND = "revision_notes"
NAME = "条目-用户意见.md"
PROMPT_PREFIX = "条目修订说明："
REVISABLE = {"foreground"}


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
    if manifest.get("version") != version or manifest.get("key") != key:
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
        for trace in row.get("trace") or []:
            ref = trace.get("ref") if isinstance(trace, dict) else None
            if isinstance(ref, str) and ref.strip():
                refs.append(ref)
        quantity = row.get("quantity")
        unit = row.get("unit")
        rows.append(
            {
                "item_id": item_id,
                "label": str(row.get("flow") or row.get("name") or item_id),
                "quantity": quantity,
                "unit": unit if isinstance(unit, str) else "",
                "refs": list(dict.fromkeys(refs)),
            }
        )
    return rows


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
        "请按稳定条目 ID 定位。界面重排后仍以 ID 为准。如何改稿、是否重算下游、如何保留用户点名留下的内容，由你根据本稿和资料自行决定。",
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
                "## 本轮补充资料",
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
        amount = " ".join(
            part for part in (_text(row["quantity"]), row["unit"]) if part and part != "—"
        ) or "—"
        refs = "；".join(row["refs"]) if row["refs"] else "—"
        lines.extend(
            [
                f"### `{row['item_id']}`　{row['label']}",
                "",
                f"- 原值：{amount}",
                f"- 原出处：{refs}",
                f"- 用户要求：{item['request'].strip()}",
                "",
            ]
        )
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
