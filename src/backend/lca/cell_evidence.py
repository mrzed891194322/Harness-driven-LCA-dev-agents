"""Check literal single-cell and anchored text evidence in the staged sources.

Ranges, narrative locators and formulas are outside the comparison. Empty cells
can be covered by a merged header. Dates and display formats are not inferred.
"""

from __future__ import annotations

import math
import re
from collections import defaultdict
from contextlib import contextmanager
from decimal import Decimal, InvalidOperation
from typing import NamedTuple
from zipfile import ZipFile, is_zipfile

from openpyxl import load_workbook
from openpyxl.utils import column_index_from_string

from . import sources, text_evidence
from .storage import Project

_CELL = re.compile(r"(.+)!\$?([A-Za-z]{1,3})\$?([1-9][0-9]{0,6})")


class _Claim(NamedTuple):
    path: str
    ref: str
    value: str | int | float
    unit: str | None = None
    result_unit: str | None = None
    percentage: bool = False
    require_literal: bool = False
    same_basis: bool = False


def _literal_inputs(path, inputs, unit, foreground):
    for i, item in enumerate(inputs):
        # An observed input can be the corrected value. The source claim is
        # checked against raw and the adopted correction against the operand.
        if (
            item.get("calculation_id")
            or item.get("item_id")
            or (foreground and item.get("observation"))
        ):
            continue
        ref = item.get("ref")
        value = item.get("quantity")
        if isinstance(ref, str) and isinstance(value, (int, float)):
            yield _Claim(
                f"{path}/inputs/{i}/ref",
                ref,
                value,
                item.get("unit"),
                unit if len(inputs) == 1 else None,
            )


def _claims(data):
    foreground = data.get("type") == "foreground@5"
    current = foreground or data.get("type") in ("mapping@4", "model@1")
    basis = data.get("reference_flow")
    if basis and isinstance(basis.get("ref"), str):
        yield _Claim(
            "/reference_flow/ref",
            basis["ref"],
            basis["quantity"],
            basis.get("unit") if current else None,
        )
    for key, field in (("processes", "reference_quantity"), ("links", "quantity")):
        for i, entry in enumerate(
            data.get(key, []) if data.get("type") == "model@1" else []
        ):
            yield _Claim(f"/{key}/{i}/ref", entry["ref"], entry[field], entry["unit"])
    for i, item in enumerate(data["data"]["items"]):
        for j, trace in enumerate(item["trace"]):
            path = f"/data/items/{i}/trace/{j}"
            if trace["origin"] == "source":
                yield _Claim(
                    path + "/ref",
                    trace["ref"],
                    trace["raw"]["value"],
                    trace["raw"].get("unit") if current else None,
                    require_literal=(
                        foreground
                        and item["state"] == "unknown"
                        and "selection" not in item
                        and trace["fields"] == ["quantity"]
                    ),
                    same_basis=foreground and "evidence_id" in trace,
                )
            elif foreground and not trace.get("calculation_id"):
                yield from _literal_inputs(
                    path, trace.get("inputs", []), item.get("unit"), True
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


@contextmanager
def _open_book(project, metadata, sid):
    with sources.staged_file(project, metadata, sid) as stream:
        if b"%PDF-" in stream.read(1024) or not is_zipfile(stream):
            yield None
            return
        with ZipFile(stream) as archive:
            if "xl/workbook.xml" not in archive.namelist():
                yield None
                return
            if (
                sum(x.file_size for x in archive.infolist())
                > sources._MAX_OFFICE_EXPANSION
            ):
                raise ValueError("Office preview budget exceeded")
        stream.seek(0)
        book = load_workbook(stream, read_only=True, keep_links=False)
        try:
            yield book
        finally:
            book.close()


def _address(address):
    match = _CELL.fullmatch(address.strip())
    if not match:
        return None
    title, letter, index = match.groups()
    if title.startswith("'") and title.endswith("'"):
        title = title[1:-1].replace("''", "'")
    return title.casefold(), int(index), column_index_from_string(letter.upper())


def literal_key(ref: str):
    """Ignore Excel absolute/relative spelling when comparing cited operands."""
    sid, _, address = ref.partition("#")
    return sid, _address(address) or address.strip()


def read_cell(
    project: Project, metadata: dict, source_id: str, locator: str
) -> int | float | str:
    """Copy one unambiguous XLSX literal. Never infer or evaluate a formula."""
    parsed = _address(locator)
    if not parsed:
        raise ValueError("请用 工作表!单元格 定位一个原始读数。")
    title, row, col = parsed
    if row > 1048576 or col > 16384:
        raise ValueError("所引单元格超出工作表范围。")
    try:
        with _open_book(project, metadata, source_id) as book:
            if book is not None:
                for sheet in book.worksheets:
                    if sheet.title.casefold() != title:
                        continue
                    sheet.reset_dimensions()
                    cell = sheet.cell(row=row, column=col)
                    value = cell.value
                    if cell.data_type in ("n", "s", "inlineStr") and (
                        (isinstance(value, str) and value.strip())
                        or type(value) is int
                        or (type(value) is float and math.isfinite(value))
                    ):
                        return value
                    break
    except Exception as exc:
        raise ValueError(f"无法核验本轮工作表（{type(exc).__name__}）。") from None
    raise ValueError("未找到可直接照录的 XLSX 文本或数字，空白、日期及公式请另行核实。")


def check_cells(
    project: Project, data: dict, metadata: dict, *, strict_lines=False
) -> list[dict]:
    """Run after output structure and binding checks. Never read archived originals."""
    return _check_claims(
        project,
        metadata,
        list(_claims(data)),
        direct_model=data.get("type") == "model@1",
        strict_lines=strict_lines,
    )


def check_calculation_inputs(
    project: Project, metadata: dict, records: dict, *, foreground: bool = False
) -> list[dict]:
    """Check direct original-source operands, not linked intermediate quantities."""
    claims = []
    for key, record in records.items():
        claims.extend(
            _literal_inputs(
                f"/calculations/{key}",
                record.get("inputs", []),
                record.get("unit"),
                foreground,
            )
        )
    return _check_claims(project, metadata, claims)


def _check_claims(project, metadata, claims, *, direct_model=False, strict_lines=False):
    if not project.workspace:
        return []
    available = {s["id"] for s in metadata.get("sources", [])}
    allowed = set(metadata.get("source_ids", available))
    pending = {}
    errors = text_evidence.check_lines(
        project, metadata, claims, direct_model=direct_model, strict_lines=strict_lines
    )

    def reject(claim, message):
        if len(errors) < 40:
            errors.append(
                {"path": claim.path, "code": "cell_evidence", "message": message}
            )

    for claim in claims:
        sid, _, address = claim.ref.partition("#")
        parsed = _address(address)
        if claim.require_literal and not (
            sid in available
            and (
                parsed
                or text_evidence.line_locator(address)
                or text_evidence.paragraph_locator(address)
            )
        ):
            reject(
                claim,
                "缺量请用 unsupported。保留原始数量须引用可核实的行、段落或单元格。",
            )
            continue
        if (
            (
                parsed
                or text_evidence.line_locator(address)
                or text_evidence.paragraph_locator(address)
            )
            and sid not in allowed
            and not (sid == "notes" and metadata.get("has_notes"))
        ):
            reject(claim, "该原件定位的资料 ID 未绑定，请引用本轮选中的原件。")
            continue
        if sid not in available or not parsed:
            continue
        title, row, col = parsed
        by_sheet = pending.setdefault(sid, defaultdict(list))
        by_sheet[title].append((row, col, claim))

    for sid, by_sheet in pending.items():
        try:
            with _open_book(project, metadata, sid) as book:
                if book is not None:
                    _compare(book, by_sheet, reject)
                else:
                    for sheet_claims in by_sheet.values():
                        for _, _, claim in sheet_claims:
                            if claim.require_literal:
                                reject(
                                    claim,
                                    "无法核实原始数量，请核对工作表或按缺量记录。",
                                )
        except Exception as exc:
            # Workbook parsers can raise format-specific exceptions. Fail closed,
            # with no local paths, data values or server text in the error.
            reject(
                next(iter(by_sheet.values()))[0][2],
                f"无法复核工作区资料或超出预览预算（{type(exc).__name__}），请核对原件。",
            )
    return errors


def check_factor_sources(project, metadata, items, scenarios):
    """Check raw values, not amounts or other outputs of the factor calculation."""
    claims = []
    for i, item in enumerate(items):
        for field, unit in (("activity", "unit"), ("factor", "factor_unit")):
            claims.append(
                _Claim(
                    f"items[{i}].{field}_ref",
                    item[field + "_ref"],
                    item[field],
                    item[unit],
                )
            )
    # A displayed percentage can be stored as a fraction in Excel. Do not
    # compare those cells to percentage points without display information.
    by_id = {item["id"]: item for item in items}
    for i, scenario in enumerate(scenarios):
        ref = scenario["ref"]
        path = f"scenarios[{i}].ref"
        if "after" in scenario:
            item = by_id[scenario["changed_id"]]
            field = "unit" if scenario["changed_field"] == "activity" else "factor_unit"
            claims.append(_Claim(path, ref, scenario["after"], item[field]))
        elif not _address(ref.partition("#")[2]):
            claims.append(_Claim(path, ref, scenario["change_pct"], percentage=True))
    return _check_claims(project, metadata, claims)
