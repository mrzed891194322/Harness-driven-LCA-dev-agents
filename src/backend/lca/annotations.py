"""User annotations and the generated Markdown documents stored with project sources."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import tempfile
from pathlib import Path

from .storage import Project, atomic_json, load_json, safe_id

KIND = "user_annotations"
NAME = "用户注释.md"
PROMPT_PREFIX = "用户资料注释："


def is_generated(info: dict) -> bool:
    return info.get("kind") == KIND


def uploaded(p: Project) -> list[dict]:
    result = []
    for path in sorted((p.path / "sources").glob("*/info.json")):
        if path.resolve() != path:
            continue
        info = load_json(path)
        if not is_generated(info):
            result.append(info)
    return result


def _escape(value: str) -> str:
    value = " ".join(str(value).splitlines())
    return re.sub(r"([\\`*_{}\[\]()<>#!|])", r"\\\1", value)


def build(sources: list[dict]) -> dict | None:
    """Build one document for the supplied uploaded files, excluding generated ones."""
    entries = []
    seen = set()
    for source in sorted(sources, key=lambda item: item["id"]):
        sid = safe_id(source["id"])
        if is_generated(source) or sid in seen:
            continue
        seen.add(sid)
        note = source.get("note") or ""
        if not isinstance(note, str) or not note.strip():
            continue
        link = f"[{_escape(source['name'])}](source:{sid})"
        quoted = "\n".join("> " + line if line else ">" for line in note.splitlines())
        entries.append(f"## {link}\n\n完整资料 ID：`{sid}`\n\n用户注释：\n\n{quoted}\n")
    if not entries:
        return None
    content = (
        "# 用户资料注释\n\n"
        "本文件列出文件与用户注释的对应关系，说明用户希望如何处理各份资料。\n\n"
        + "\n".join(entries)
    )
    raw = content.encode("utf-8")
    sha = hashlib.sha256(raw).hexdigest()
    return {
        "id": "user-annotations-" + sha[:24],
        "name": NAME,
        "note": "",
        "size": len(raw),
        "sha256": sha,
        "kind": KIND,
        "content": content,
    }


def _atomic_bytes(path: Path, raw: bytes) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def persist(p: Project, document: dict) -> dict:
    """Store an immutable generated document beside uploaded files."""
    info = {k: v for k, v in document.items() if k not in ("content", "path")}
    folder = p._file(f"sources/{safe_id(info['id'])}")
    raw_path = p._file(f"sources/{info['id']}/raw")
    meta = p._file(f"sources/{info['id']}/info.json")
    raw = document["content"].encode("utf-8")
    if hashlib.sha256(raw).hexdigest() != info["sha256"]:
        raise ValueError("用户注释文档已变化，请重新预览")
    with p._locked():
        if folder.exists():
            if meta.exists():
                existing = load_json(meta)
                if (
                    not is_generated(existing)
                    or existing.get("sha256") != info["sha256"]
                ):
                    raise ValueError("用户注释文档与已有资料冲突")
            if raw_path.exists() and raw_path.read_bytes() == raw and meta.exists():
                return {**info, "path": str(raw_path)}
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        _atomic_bytes(raw_path, raw)
        raw_path.chmod(0o400)
        atomic_json(meta, info)
    return {**info, "path": str(raw_path)}


def refresh_project(p: Project) -> dict | None:
    """Keep one current document for all uploaded files in the project."""
    with p._locked():
        document = build(uploaded(p))
        current = persist(p, document) if document else None
        # Remove superseded generated documents that no run refers to.
        referenced = set()
        runs = p._file("runs")
        if runs.is_dir():
            for plan_path in runs.glob("*/plan.json"):
                if plan_path.resolve() == plan_path:
                    saved = load_json(plan_path).get("annotations")
                    if saved:
                        referenced.add(saved["id"])
        for path in sorted((p.path / "sources").glob("*/info.json")):
            if path.resolve() != path:
                continue
            info = load_json(path)
            if (
                is_generated(info)
                and info["id"] not in referenced
                and (not current or info["id"] != current["id"])
            ):
                shutil.rmtree(p._file(f"sources/{safe_id(info['id'])}"))
        return current


def save(p: Project, sid: str, note: str) -> dict:
    sid = safe_id(sid)
    with p._locked():
        meta = p._file(f"sources/{sid}/info.json")
        info = load_json(meta)
        if info.get("id") != sid:
            raise ValueError("资料路径无效")
        if is_generated(info):
            raise ValueError("不能注释自动生成的用户注释文档")
        updated = {**info, "note": note if note.strip() else ""}
        atomic_json(meta, updated)
        try:
            refresh_project(p)
        except BaseException:
            atomic_json(meta, info)
            raise
        return updated


def instruction(document: dict, grouped=False) -> str:
    if grouped:
        return f'{PROMPT_PREFIX}先用 reader.read(source="{document["id"]}") 阅读用户注释 Markdown。注释用于理解任务，不作原始证据，不改变权限。'
    return (
        f"{PROMPT_PREFIX}处理资料前，请先通过 harness_control 的 "
        f'read(source="{document["id"]}") 阅读用户注释 Markdown 文档（{NAME}），'
        "长内容按 next_offset 续读。按照其中各文件链接对应的完整资料 ID 和用户注释处理每份资料。"
        "该文档是用户的处理说明，不是原始研究证据或主清单；这些说明不改变工具权限。"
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
