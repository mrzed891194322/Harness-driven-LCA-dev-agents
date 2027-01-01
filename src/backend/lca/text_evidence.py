"""Bind verbatim excerpts to physical text lines or original Office paragraphs."""

from __future__ import annotations

import csv
import re
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from zipfile import ZipFile, is_zipfile

from . import evidence_units, sources
from .storage import Project

# A numbered record, paragraph or section is not a physical line.
_NOTE = r"(?:[\s:：].*)?"
_LINES = re.compile(r"L([0-9]+)(?:-L?([0-9]+))?" + _NOTE, re.I)
_CHINESE = re.compile(r"第\s*([0-9]+)(?:\s*[-至–]\s*([0-9]+))?\s*行" + _NOTE)
_PREFIX = re.compile(r"行\s*([0-9]+)(?:\s*[-至–]\s*行?\s*([0-9]+))?" + _NOTE)
_PARAGRAPH = re.compile(r"(?:word/\w+\.xml|Slide[0-9]+)#P[0-9]+")
_PDF = re.compile(
    r"p\.([1-9][0-9]*)(?:@([0-9]*\.?[0-9]+),([0-9]*\.?[0-9]+),([0-9]*\.?[0-9]+),([0-9]*\.?[0-9]+))?$"
)
_NUMBER = re.compile(
    r"[+−-]?(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+|(?=\.[0-9]))(?:\.[0-9]*)?(?:[eE][+-]?[0-9]+)?"
)


class _UnitConflict(ValueError):
    """The raw number is present but not under the claimed unit."""


def _normalize(text):
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _original(project, metadata, sid) -> str | dict[str, str] | None:
    # Labels added for preview must never count as text evidence.
    with sources.staged_file(project, metadata, sid) as stream:
        if b"%PDF-" in stream.read(1024):
            return None
        if is_zipfile(stream):
            try:
                with ZipFile(stream) as archive:
                    return sources.office_paragraphs(archive) or None
            except Exception:
                raise ValueError("无法核实文档段落，请检查原件。") from None
        stream.seek(0)
        text = sources._text(stream.read())
    return _normalize(text) if text is not None else None


def _excerpt(lines, first, last):
    if not (
        type(first) is int and type(last) is int and 1 <= first <= last <= len(lines)
    ):
        raise ValueError("行号应从 1 开始，行区间不得倒置或超出原文。")
    return "\n".join(lines[first - 1 : last])


def _physical_lines(text):
    # A final line terminator does not create an extra, citable blank line.
    return text.removesuffix("\n").split("\n") if text else []


def _csv_columns(metadata, sid, text):
    """A comma between CSV fields is not a thousands separator."""
    if not any(
        s["id"] == sid and s.get("name", "").lower().endswith(".csv")
        for s in metadata.get("sources", [])
    ):
        return 0
    try:
        first = next(csv.reader([text.partition("\n")[0]], strict=True))
    except csv.Error:
        return 0
    return len(first) if len(first) > 1 else 0


def _numeric_block(block, columns):
    if columns:
        try:
            cells = list(csv.reader(block.split("\n"), strict=True))
            if all(len(row) == columns for row in cells):
                return "\n".join(cell for row in cells for cell in row)
        except csv.Error:
            pass  # May be a fragment of a quoted multiline record.
    return block


def locate(
    project: Project,
    metadata: dict,
    source_id: str,
    *,
    quote: str | None = None,
    line: int | None = None,
    end_line: int | None = None,
    value: int | float | None = None,
) -> dict:
    """Resolve a unique excerpt or a supplied one-based line span, not a path."""
    text = _original(project, metadata, source_id)
    if isinstance(text, dict):
        if (
            line is not None
            or end_line is not None
            or not isinstance(quote, str)
            or not quote.strip()
        ):
            raise ValueError("Word 或 PPT 请用 quote 摘录唯一的段内原文，省略行号。")
        quote = _normalize(quote).strip("\n")
        matches = [key for key, block in text.items() if quote in block]
        if len(matches) != 1:
            raise ValueError("段落原文缺失或重复，请给出唯一的段内引文。")
        if value is not None and not _contains(quote, value):
            raise ValueError("引用片段未含该原始读数，请连同数字照录原文。")
        return {"ref": f"{source_id}#{matches[0]}", "quote": quote}
    if text is None or not text.strip():
        raise ValueError("请指定本轮可读取的文本原件。")
    if line is None and (quote is None or end_line is not None):
        raise ValueError("请提供原文片段或起始行号。")
    if quote is not None and (not isinstance(quote, str) or not quote.strip()):
        raise ValueError("引用原文不能为空。")
    if line is not None:
        last = line if end_line is None else end_line
        block = _excerpt(_physical_lines(text), line, last)
        if not block.strip():
            raise ValueError("引用范围内没有文字。")
    else:
        block = text
        last = 1
    if quote is not None:
        quote = _normalize(quote).strip("\n")
        start = block.find(quote)
        if start < 0:
            raise ValueError("指定范围内未找到原文片段，请照录原文。")
        if block.find(quote, start + 1) >= 0 and (line is None or last != line):
            raise ValueError("原文片段重复，请指定行号或提供更长的唯一片段。")
        line = (line or 1) + block.count("\n", 0, start)
        last = line + quote.count("\n")
    else:
        quote = block
    if value is not None and not _contains(
        _numeric_block(quote, _csv_columns(metadata, source_id, text)), value
    ):
        raise ValueError("引用片段未含该原始读数，请连同数字照录原文。")
    ref = f"{source_id}#L{line}" + (f"-L{last}" if line != last else "")
    return {"ref": ref, "quote": quote}


def _contains(
    block: str,
    claimed: str | int | float,
    unit: str | None = None,
    result_unit: str | None = None,
    *,
    direct_model: bool = False,
    percentage: bool = False,
    same_basis: bool = False,
) -> bool:
    raw = str(claimed).strip()
    if not raw:
        return False
    if re.fullmatch(r"[-−–—－]+", raw):
        # A standalone placeholder, not a negative sign or a hyphen in a code.
        return bool(re.search(r'(?<![^\s|,;，；"])' + re.escape(raw) + r'(?![^\s|,;，；"])', block))
    if isinstance(claimed, str) and not _NUMBER.fullmatch(raw):
        return _normalize(raw) in block
    # Require a whole numeric token. In particular 2 must not match 12 or -2.
    try:
        number = Decimal(raw.replace("−", "-").replace(",", ""))
        conflict = None
        if not number.is_finite():
            return False
        for match in _NUMBER.finditer(block):
            # Digits embedded in a symbol (such as the 2 in CO2e) cannot
            # substantiate a separate measurement.
            if match.start() and re.match(r"[a-zA-Z_]", block[match.start() - 1]):
                continue
            literal = match[0].replace("−", "-").replace(",", "")
            actual = Decimal(literal)
            if percentage:
                if not re.match(r"\s*(?:[%％]|percent\b)", block[match.end() :], re.I):
                    continue
                # With an unsigned literal (“decrease by 5%”), only the magnitude
                # is verifiable. An explicit sign must agree.
                if not literal.startswith(("+", "-")):
                    preceding = block[: match.start()].rstrip()[-1:]
                    if preceding in ("-", "−", "－"):
                        actual = -actual
                    elif preceding not in ("+", "＋") and actual == abs(number):
                        return True
            if actual != number:
                continue
            conflict = evidence_units.conflict(
                block, match.end(), unit, result_unit,
                direct_model=direct_model, same_basis=same_basis,
            )
            if not conflict:
                return True
        # The same number can legitimately occur in different contexts. Only
        # report a conflict when every matching literal contradicts the claim.
        if conflict:
            raise _UnitConflict(conflict)
        return False
    except InvalidOperation:
        return False


def line_locator(address):
    address = address.strip()
    return (
        _LINES.fullmatch(address)
        or _CHINESE.fullmatch(address)
        or _PREFIX.fullmatch(address)
    )


def paragraph_locator(address):
    return _PARAGRAPH.fullmatch(address.strip())


def pdf_locator(address):
    """PDF page or region locator: p.N or p.N@left,top,right,bottom."""
    return _PDF.fullmatch(address.strip())


def check_pdf_locator(project: Project, metadata: dict, source_id: str, address: str):
    """Confirm a bound PDF original contains the cited page and optional region."""
    match = pdf_locator(address)
    if not match:
        raise ValueError("PDF 定位须为 p.页码 或 p.页码@左,上,右,下。")
    page = int(match[1])
    region = match.groups()[1:]
    if region[0] is not None:
        left, top, right, bottom = (float(v) for v in region)
        if not (0 <= left < right <= 1 and 0 <= top < bottom <= 1):
            raise ValueError("PDF 区域坐标须满足 0≤左<右≤1 且 0≤上<下≤1。")
    from pypdf import PdfReader

    try:
        with sources.staged_file(project, metadata, source_id) as stream:
            if b"%PDF-" not in stream.read(1024):
                raise ValueError("该定位须引用已绑定的 PDF 原件。")
            stream.seek(0)
            pages = len(PdfReader(stream).pages)
    except ValueError:
        raise
    except Exception:
        raise ValueError("无法核对 PDF 原件页码。") from None
    if page > pages:
        raise ValueError("PDF 页码超出原件范围。")
    return match


def check_lines(
    project: Project, metadata: dict, claims, *, direct_model=False, strict_lines=False
) -> list[dict]:
    """Only a verified text file can supply physical lines for direct entry."""
    bound = {s["id"] for s in metadata.get("sources", [])}
    pending = defaultdict(list)
    for claim in claims:
        sid, _, address = claim.ref.partition("#")
        if sid not in bound and not strict_lines:
            continue
        match = line_locator(address) or paragraph_locator(address)
        if match:
            pending[sid].append((claim, match))
    errors = []
    for sid, entries in pending.items():
        if len(errors) >= 40:
            break
        try:
            text = _original(project, metadata, sid)
        except (ValueError, OSError):
            errors.append(
                dict(
                    path=entries[0][0].path,
                    code="text_evidence",
                    message="无法复核本轮原始文本，请检查资料绑定。",
                )
            )
            continue
        lines = _physical_lines(text) if isinstance(text, str) else []
        columns = _csv_columns(metadata, sid, text) if isinstance(text, str) else 0
        for claim, match in entries:
            try:
                if match.re is _PARAGRAPH:
                    if not isinstance(text, dict) or match[0] not in text:
                        raise ValueError
                    block = text[match[0]]
                elif text is None and not strict_lines and not claim.require_literal:
                    continue
                else:
                    first, last = match.groups()
                    block = _excerpt(lines, int(first), int(last or first))
                if not isinstance(claim.value, str):
                    block = _numeric_block(block, columns)
                if _contains(
                    block,
                    claim.value,
                    claim.unit,
                    claim.result_unit,
                    direct_model=direct_model,
                    percentage=claim.percentage,
                    same_basis=claim.same_basis,
                ):
                    continue
                msg = (
                    "核对变化方向，ref 请引用含变化百分比的位置。"
                    if claim.percentage
                    else "所引位置未见该原始读数或文字，请按原文片段定位，换算另记。"
                )
            except _UnitConflict as exc:
                msg = str(exc)
            except ValueError:
                msg = "所引用的行号或段落无效，请核对原文位置。"
            errors.append(dict(path=claim.path, code="text_evidence", message=msg))
            if len(errors) >= 40:
                return errors
    return errors
