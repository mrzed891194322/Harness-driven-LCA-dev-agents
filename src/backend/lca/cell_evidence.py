"""Check literal single-cell evidence in the current run's staged spreadsheets.

Ranges, narrative locators and formulas are outside the comparison. Empty cells
can be covered by a merged header. Dates and display formats are not inferred.
"""

from __future__ import annotations

import hashlib
import re
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from typing import NamedTuple
from zipfile import ZipFile, is_zipfile

from openpyxl import load_workbook
from openpyxl.utils import column_index_from_string

from . import sources
from .storage import Project, safe_id

_CELL = re.compile(r"(.+)!\$?([A-Za-z]{1,3})\$?([1-9][0-9]{0,6})")


class _Claim(NamedTuple):
    path: str
    ref: str
    value: str | int | float


def _claims(data):
    if basis := data.get("reference_flow"):
        yield _Claim("/reference_flow/ref", basis["ref"], basis["quantity"])
    for i, item in enumerate(data["data"]["items"]):
        for j, trace in enumerate(item["trace"]):
            if trace["origin"] == "source":
                yield _Claim(
                    f"/data/items/{i}/trace/{j}/ref",
                    trace["ref"],
                    trace["raw"]["value"],
                )


def _matches(actual, claimed) -> bool:
    if isinstance(actual, str) and isinstance(claimed, str):
        return actual.strip() == claimed.strip()
    try:
        return Decimal(str(actual)) == Decimal(str(claimed))
    except InvalidOperation:
        return False


def _compare(book, by_sheet, reject):
    sheets = {s.title.casefold(): s for s in book.worksheets}
    for title, claims in by_sheet.items():
        sheet = sheets.get(title)
        if sheet is None:
            if "!" in title or any(c in title for c in "[]:*?/\\"):
                # Multiple cells or a descriptive locator, not one sheet title.
                continue
            for _, _, claim in claims:
                reject(claim, "未找到所引用的工作表，请核对原件定位。")
            continue
        by_row = defaultdict(list)
        for row, column, claim in claims:
            if column > 16384 or row > 1048576:
                reject(claim, "所引单元格超出工作表范围。")
                continue
            by_row[row].append((column, claim))
        if not by_row:
            continue
        # Some writers underreport worksheet dimensions. Iterate once, reading
        # formulas as formulas (never evaluating or trusting a cached value).
        sheet.reset_dimensions()
        for n, cells in enumerate(sheet.iter_rows(max_row=max(by_row)), 1):
            for col, claim in by_row.get(n, ()):
                if col > len(cells):
                    continue
                cell = cells[col - 1]
                if cell.value is None or cell.data_type not in ("n", "s", "inlineStr"):
                    continue
                if not _matches(cell.value, claim.value):
                    reject(
                        claim,
                        "单元格原值与引用读数不一致，请核对定位和原始值，换算另记。",
                    )


def _check_book(project, source, by_sheet, reject):
    # Never follow a caller-supplied path, including metadata from another run.
    raw = project._file(f"sources/{safe_id(source['id'])}/raw")
    with raw.open("rb") as stream:
        if source.get("sha256") != hashlib.file_digest(stream, "sha256").hexdigest():
            raise ValueError("source binding changed")
        stream.seek(0)
        if b"%PDF-" in stream.read(1024) or not is_zipfile(stream):
            return
        with ZipFile(stream) as archive:
            if "xl/workbook.xml" not in archive.namelist():
                return
            if (
                sum(x.file_size for x in archive.infolist())
                > sources._MAX_OFFICE_EXPANSION
            ):
                raise ValueError("Office preview budget exceeded")
        stream.seek(0)
        book = load_workbook(stream, read_only=True, keep_links=False)
        try:
            _compare(book, by_sheet, reject)
        finally:
            book.close()


def check_cells(project: Project, data: dict, metadata: dict) -> list[dict]:
    """Run after mapping structure and binding checks. Never read archived originals."""
    if not project.workspace:
        return []
    available = {s["id"]: s for s in metadata.get("sources", [])}
    pending = {}
    errors = []

    def reject(claim, message):
        if len(errors) < 40:
            errors.append(
                {"path": claim.path, "code": "cell_evidence", "message": message}
            )

    for claim in _claims(data):
        sid, _, address = claim.ref.partition("#")
        match = _CELL.fullmatch(address.strip())
        if sid not in available or not match:
            continue
        title, letter, index = match.groups()
        if title.startswith("'") and title.endswith("'"):
            title = title[1:-1].replace("''", "'")
        col, row = column_index_from_string(letter.upper()), int(index)
        by_sheet = pending.setdefault(sid, defaultdict(list))
        by_sheet[title.casefold()].append((row, col, claim))

    for sid, by_sheet in pending.items():
        try:
            _check_book(project, available[sid], by_sheet, reject)
        except Exception as exc:
            # Workbook parsers can raise format-specific exceptions. Fail closed,
            # with no local paths, data values or server text in the error.
            reject(
                next(iter(by_sheet.values()))[0][2],
                f"无法复核工作区资料或超出预览预算（{type(exc).__name__}），请核对原件。",
            )
    return errors
