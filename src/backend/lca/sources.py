"""Read selected evidence by its contents, independently of the workflow choice.

Source files stay byte-for-byte intact. The text projection is for inspection.
The same reader dispatches authorized PDF operations to the PDF parser.
"""

from __future__ import annotations

import hashlib
import json
import re
from contextlib import contextmanager
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile, is_zipfile

from defusedxml.ElementTree import fromstring
from openpyxl import load_workbook

from .pages import fits, page
from .storage import Project, safe_id

# This is an expansion budget for the optional Office text preview, not a file
# type, row count, sheet count or upload restriction.
_MAX_OFFICE_EXPANSION = 128 * 1024 * 1024


@contextmanager
def staged_file(project: Project, metadata: dict, source_id: str):
    """Read only bound originals, even if a caller supplied a different path."""
    source = next(
        (s for s in metadata.get("sources", []) if s["id"] == source_id), None
    )
    if not project.workspace or source is None:
        raise ValueError("当前工作区未绑定该原件。")
    try:
        path = project._file(f"sources/{safe_id(source_id)}/raw")
        stream = path.open("rb")
    except (ValueError, OSError):
        raise ValueError("无法读取本轮原件，请检查资料绑定。") from None
    with stream:
        if source.get("sha256") != hashlib.file_digest(stream, "sha256").hexdigest():
            raise ValueError("资料在绑定后发生变化，请重新确认输入。")
        stream.seek(0)
        yield stream


def line_at(text: str, offset: int) -> int:
    """One-based physical line of a Unicode character. A CRLF is one break."""
    return (
        1
        + text.count("\n", 0, offset)
        + text.count("\r", 0, offset)
        - text.count("\r\n", 0, offset + 1)
    )


def _line_page(text: str, offset: int, limit: int, **extra) -> dict:
    """Keep text byte-for-byte reconstructible. Only label the visible fragment."""
    first = line_at(text, offset)
    while True:
        result = page(text, offset, limit, **extra)
        part = result["text"]
        if not part:
            return result
        # The first fragment may start midway through a line. Offset 0 points
        # to that fragment. All later positions begin a new physical line.
        starts = [0] + [
            m.end() for m in re.finditer(r"\r\n?|\n", part) if m.end() < len(part)
        ]
        result.update(
            line_start=first, line_end=first + len(starts) - 1, line_offsets=starts
        )
        if fits(result):
            return result
        # A page of short lines may have more index bytes than content.
        limit = len(part) // 2
        if not limit:
            raise ValueError("元数据过长，请精简名称或备注。")


def _xlsx(raw: bytes) -> str:
    """Show both formula and cached value. Never run code or recalculate."""
    formulas = load_workbook(BytesIO(raw), read_only=True, keep_links=False)
    try:
        values = load_workbook(
            BytesIO(raw), read_only=True, keep_links=False, data_only=True
        )
        try:
            lines = []
            for sheet in formulas.worksheets:
                cache = values[sheet.title]
                # Exporters sometimes report A1:A1 even for populated sheets.
                for view in (sheet, cache):
                    view.reset_dimensions()
                actual = sheet.iter_rows(max_row=1048576)
                cached = cache.iter_rows(max_row=1048576, values_only=True)
                lines.append(f"[工作表 {sheet.title}]")
                for row, row_values in zip(actual, cached, strict=True):
                    for cell, value in zip(row, row_values, strict=True):
                        if cell.value is None:
                            continue
                        source = getattr(cell.value, "text", cell.value)
                        item = json.dumps(source, default=str, ensure_ascii=False)
                        if cell.data_type == "f":
                            item += " cached=" + json.dumps(
                                value, default=str, ensure_ascii=False
                            )
                        lines.append(f"[{sheet.title}!{cell.coordinate}] {item}")
            return "\n".join(lines)
        finally:
            values.close()
    finally:
        formulas.close()


def _parts(archive: ZipFile):
    """Walk only package-internal text parts, in the actual presentation order."""
    names = set(archive.namelist())
    if "word/document.xml" in names:
        yield "word/document.xml", "word/document.xml"
        for name in sorted(names):
            if re.fullmatch(r"word/(?:header|footer|footnotes|endnotes)\d*\.xml", name):
                yield name, name
        return
    if "ppt/presentation.xml" not in names:
        return
    slides = fromstring(archive.read("ppt/presentation.xml"), forbid_dtd=True)
    rels = fromstring(archive.read("ppt/_rels/presentation.xml.rels"), forbid_dtd=True)
    targets = {}
    for rel in rels:
        if rel.get("TargetMode", "Internal") != "Internal":
            continue
        if not rel.get("Type", "").endswith("/slide"):
            continue
        target = rel.get("Target", "").removeprefix("/ppt/")
        if re.fullmatch(r"slides/slide[0-9]+\.xml", target):
            key = rel.attrib["Id"]
            if key in targets:
                raise ValueError("幻灯片关系编号重复。")
            targets[key] = "ppt/" + target
    seen = set()
    for n, slide in enumerate(slides.findall("./{*}sldIdLst/{*}sldId"), 1):
        # r:id is the relationship, whereas id is only a slide number.
        rid = next((v for k, v in slide.attrib.items() if k.endswith("}id")), None)
        part = targets.get(rid)
        if not part or part in seen:
            raise ValueError("无法核实幻灯片顺序。")
        seen.add(part)
        yield f"Slide{n}", part


def office_paragraphs(archive: ZipFile) -> dict[str, str]:
    """Use exactly the same paragraph anchors for inspection and evidence checks."""
    if sum(item.file_size for item in archive.infolist()) > _MAX_OFFICE_EXPANSION:
        raise ValueError("Office preview budget exceeded")
    result = {}
    for label, section in _parts(archive):
        root = fromstring(archive.read(section), forbid_dtd=True)
        for i, paragraph in enumerate(root.iterfind(".//{*}p"), 1):
            text = []
            for child in paragraph.iter():
                tag = child.tag.rsplit("}", 1)[-1]
                if tag == "t":
                    text.append(child.text or "")
                elif tag in {"br", "cr", "tab"}:
                    text.append("\t" if tag == "tab" else "\n")
            if text:
                result[f"{label}#P{i}"] = "".join(text)
    return result


def _text(raw: bytes) -> str | None:
    if raw.startswith((b"\xff\xfe\0\0", b"\0\0\xfe\xff")):
        encodings = ("utf-32",)
    elif raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        encodings = ("utf-16",)
    elif b"\0" in raw:
        return None
    else:
        encodings = ("utf-8-sig", "gb18030")
    for encoding in encodings:
        try:
            decoded = raw.decode(encoding)
        except UnicodeDecodeError:
            continue
        if all(ch >= " " or ch in "\t\n\r\f" for ch in decoded):
            return decoded
    return None


def _preview(raw: bytes) -> tuple[str, str, bool]:
    fmt = "binary"
    try:
        if b"%PDF-" in raw[:1024]:
            return (
                "pdf",
                "PDF 请用 reader.read 传 source 和 page，底层由 file_reader 处理。",
                False,
            )
        if is_zipfile(BytesIO(raw)):
            with ZipFile(BytesIO(raw)) as archive:
                names = set(archive.namelist())
                if (
                    sum(item.file_size for item in archive.infolist())
                    > _MAX_OFFICE_EXPANSION
                ):
                    return (
                        "archive",
                        "解压内容超出预览预算，请分批提供资料。",
                        False,
                    )
                if "xl/workbook.xml" in names:
                    fmt = "xlsx"
                    return fmt, _xlsx(raw), True
                if "word/document.xml" in names or "ppt/presentation.xml" in names:
                    fmt = "docx" if "word/document.xml" in names else "pptx"
                    parts = office_paragraphs(archive)
                    return fmt, "\n".join(f"[{k}] {v}" for k, v in parts.items()), True
        elif (text := _text(raw)) is not None:
            return "text", text, True
    except Exception as exc:
        # Third-party parsers raise many format-specific errors. A failed
        # preview is not evidence that the original contains no observations.
        return (
            fmt,
            f"无法解析资料（{type(exc).__name__}），请核对原件或提供可读副本。",
            False,
        )
    return (
        fmt,
        "未提供该二进制格式的文字预览，请提供原件的可读副本。",
        False,
    )


def read_source(source: dict, offset: int = 0, limit: int = 16000) -> dict:
    """Return a page of Unicode text with evidence locators and a resumable offset."""
    if type(offset) is not int or offset < 0 or type(limit) is not int or limit <= 0:
        raise ValueError("offset must be nonnegative and limit positive")
    path = Path(source["path"])
    if path.is_symlink() or path.resolve() != path.absolute():
        raise ValueError("unsafe source path")
    raw = path.read_bytes()
    if source.get("sha256") and source["sha256"] != hashlib.sha256(raw).hexdigest():
        raise ValueError("资料在绑定后发生变化，请重新确认输入。")
    fmt, text, supported = _preview(raw)
    if not text.strip():
        supported, text = False, "没有可预览的文字，请核对原件。"
    paginate = _line_page if fmt == "text" and supported else page
    return paginate(
        text,
        offset,
        limit,
        ok=True,
        id=source["id"],
        name=source["name"],
        note=source.get("note", ""),
        format=fmt,
        supported=supported,
    )
