"""Literal cell checks must be bounded, content-based and tied to this workspace."""

import hashlib
from datetime import date
from io import BytesIO
from unittest.mock import Mock

import pytest
from openpyxl import Workbook

from backend.lca import cell_evidence as cells
from backend.lca.storage import Project


@pytest.fixture
def sheet(tmp_path):
    project = Project(tmp_path, "test", workspace=True)
    book = Workbook()
    first = book.active
    first.title = "Liquid phase"
    first.append(["Batch", "Volume (L)", "Density"])
    first.append(["First", 46, 3.4, "=B2*C2", date(2022, 4, 5)])
    first.append(["Second", 93, 3.4])
    first.merge_cells("F2:G2")
    first["F2"] = "merged"
    last = book.create_sheet("Plant's output")
    last["H23"] = 212.7
    data = BytesIO()
    book.save(data)
    raw = project._file("sources/doc/raw")
    raw.parent.mkdir(parents=True)
    raw.write_bytes(data.getvalue())
    meta = {
        "sources": [
            {
                "id": "doc",
                "name": "raw.bin",
                "sha256": hashlib.sha256(raw.read_bytes()).hexdigest(),
            }
        ]
    }
    return project, raw, meta


def observed(*claims):
    trace = [
        {"origin": "source", "ref": "doc#" + addr, "raw": {"value": v}}
        for addr, v in claims
    ]
    return {"data": {"items": [{"trace": trace}]}}


def test_checks_single_cell_header_amount_and_production_basis_once(sheet, monkeypatch):
    project, _, meta = sheet
    reader = Mock(wraps=cells.load_workbook)
    monkeypatch.setattr(cells, "load_workbook", reader)
    data = observed(
        ("Liquid phase!B2", 46),
        ("Liquid phase!B1", "Volume (L)"),
        ("'Liquid phase'!$C$2", "3.40"),
    )
    data["reference_flow"] = {"ref": "doc#'Plant''s output'!H23", "quantity": 212.7}
    assert cells.check_cells(project, data, meta) == []
    assert reader.call_count == 1 and reader.call_args.kwargs["read_only"] is True
    data["reference_flow"]["quantity"] = 212.8
    data["data"]["items"][0]["trace"][0]["ref"] = "doc#Liquid phase!B3"
    data["data"]["items"][0]["trace"][1]["ref"] = "doc#Liquid phase!A1"
    errors = cells.check_cells(project, data, meta)
    assert {e["code"] for e in errors} == {"cell_evidence"}
    assert {e["path"] for e in errors} == {
        "/reference_flow/ref",
        "/data/items/0/trace/0/ref",
        "/data/items/0/trace/1/ref",
    }


def test_excludes_ranges_dates_merged_blanks_formulas_and_other_trace_types(sheet):
    project, _, meta = sheet
    data = observed(
        ("Liquid phase!D2", 100),
        ("Liquid phase!E2", "4/5/2022"),
        ("Liquid phase!G2", "merged"),
        ("Liquid phase!B2:C2", "two cells"),
        ("Liquid phase!B2, Liquid phase!B3", "two cells"),
        ("sheet page 6", "x"),
    )
    data["data"]["items"][0]["trace"].append(
        {"origin": "derived", "ref": "doc#Liquid phase!B2"}
    )
    assert cells.check_cells(project, data, meta) == []


def test_does_not_infer_xlsx_from_file_name_or_read_unstaged_sources(
    sheet, monkeypatch
):
    project, raw, meta = sheet
    data = observed(("Liquid phase!B2", 99))
    reader = Mock(side_effect=AssertionError)
    monkeypatch.setattr(cells, "load_workbook", reader)
    raw.write_bytes(b"plain text")
    meta["sources"][0].update(
        name="sample.xlsx", sha256=hashlib.sha256(raw.read_bytes()).hexdigest()
    )
    assert not cells.check_cells(project, data, meta)
    raw.unlink()
    assert not cells.check_cells(project, data, {"source_ids": ["doc"]})
    archive = Project(project.path.parents[2], "test")
    assert not cells.check_cells(archive, data, meta)
    reader.assert_not_called()


def test_requires_verified_bytes_and_safe_staged_path(sheet, monkeypatch):
    project, raw, meta = sheet
    data = observed(("Liquid phase!B2", 46))
    with monkeypatch.context() as scoped:
        scoped.setattr(cells.sources, "_MAX_OFFICE_EXPANSION", 1)
        assert cells.check_cells(project, data, meta)
    outside = project.path.parent / "private.bin"
    raw.rename(outside)
    raw.write_bytes(b"changed")
    meta["sources"][0]["path"] = str(outside)
    assert cells.check_cells(project, data, meta)
    raw.unlink()
    raw.symlink_to(outside)
    assert cells.check_cells(project, data, meta)
    meta["sources"][0]["id"] = "../private.bin"
    data["data"]["items"][0]["trace"][0]["ref"] = "../private.bin#Liquid phase!B2"
    assert cells.check_cells(project, data, meta)


def test_invalid_sheet_or_cell_reports_bound_error(sheet):
    project, _, meta = sheet
    data = observed(("Liquid phase!ZZZ111", 46), ("Missing!A1", "test"))
    assert len(cells.check_cells(project, data, meta)) == 2
