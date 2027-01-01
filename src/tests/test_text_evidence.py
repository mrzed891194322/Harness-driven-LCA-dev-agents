"""Physical line indexing, bound quote lookup and automatic cell reads."""

import hashlib
import re
from datetime import date
from io import BytesIO

import pytest
from openpyxl import Workbook

from backend.lca import cell_evidence, text_evidence
from backend.lca.pages import fits
from backend.lca.sources import read_source
from backend.lca.storage import Project


def stage(tmp_path, payload: bytes):
    project = Project(tmp_path, "pilot", workspace=True)
    path = project._file("sources/s-actual/raw")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    doc = dict(
        id="s-actual",
        name="original.unknown",
        sha256=hashlib.sha256(payload).hexdigest(),
    )
    return project, {"sources": [doc]}, {**doc, "path": str(path)}


def claims(*values):
    traces = [
        {"origin": "source", "ref": "s-actual#" + addr, "raw": {"value": value}}
        for addr, value in values
    ]
    return {"data": {"items": [{"trace": traces}]}}


@pytest.mark.parametrize("encoding", ["utf-8-sig", "utf-16", "gb18030"])
def test_line_indices_survive_midline_and_split_crlf_pages(tmp_path, encoding):
    text = "售电\r\n\n表计 47.2 kWh\r\n\r另一项\t读数\n"
    _, _, source = stage(tmp_path, text.encode(encoding))
    breaks = [m.end() for m in re.finditer(r"\r\n?|\n", text)]
    for offset in range(len(text)):
        page = read_source(source, offset=offset, limit=5)
        part = text[offset : offset + 5]
        first = 1 + sum(b <= offset for b in breaks)
        starts = [0] + [
            b - offset for b in breaks if offset < b < offset + len(part)
        ]
        assert page["text"] == "".join(
            f"L{n}: {part[a:b]}"
            for n, (a, b) in enumerate(
                zip(starts, [*starts[1:], len(part)]), first
            )
        )


@pytest.mark.parametrize("pattern", ["a\n", "甲🌲", "线\r\n序号\rB\t\n"])
def test_index_and_original_fit_same_packet(tmp_path, pattern):
    text = pattern * 9500
    _, _, source = stage(tmp_path, text.encode())
    pages = []
    idx = 0
    while True:
        page = read_source(source, idx, limit=64000)
        assert fits(page)
        first = 1 + len(re.findall(r"\r\n?|\n", text[:idx])) - int(
            text[max(0, idx - 1) : idx + 1] == "\r\n"
        )
        assert page["text"].startswith(f"L{first}: ")
        restored = re.sub(r"(^|[\r\n])L[0-9]+: ", r"\1", page["text"])
        pages.append(restored)
        idx += len(restored)
        assert len(restored) > 0
        if page["next_offset"] is None:
            break
        assert page["next_offset"] == idx
    assert "".join(pages) == text


def test_quote_match_requires_real_unique_locator(tmp_path):
    data = "发泡工序\r\n\r\n班组 A\n耗电 6 kWh\r班组 B\r\n耗电 6 kWh\r\n"
    p, meta, _ = stage(tmp_path, data.encode())

    def find(**args):
        return text_evidence.locate(p, meta, "s-actual", **args)

    assert find(quote="B\n耗电 6") == {"ref": "s-actual#L5-L6", "quote": "B\n耗电 6"}
    assert find(quote="6 kWh", line=4) == {"ref": "s-actual#L4", "quote": "6 kWh"}
    assert find(line=3, end_line=4)["quote"] == "班组 A\n耗电 6 kWh"
    with pytest.raises(ValueError, match="重复"):
        find(quote="耗电 6")
    assert find(line=6, value=6)["ref"] == "s-actual#L6"
    with pytest.raises(ValueError, match="读数"):
        find(line=4, quote="耗电", value=6)
    for params in (
        {},
        {"line": 0},
        {"line": True},
        {"line": 2},
        {"line": 7},
        {"line": 5, "end_line": 4},
        {"line": 4, "quote": "班组 A"},
        {"quote": "\t "},
        {"quote": "未出现"},
        {"end_line": 4, "quote": "耗电"},
    ):
        with pytest.raises(ValueError):
            find(**params)


def test_compare_explicit_lines_and_basis_not_paragraph_or_receipt_numbers(tmp_path):
    p, meta, _ = stage(
        tmp_path, "工段\n实际外供 1,390.25 kg\n差值 −16 kg\n库存 1.61e2 kg\n".encode()
    )
    draft = claims(
        ("L2", 1390.25),
        ("第 3 行", -16),
        ("L4", 161),
        ("L1-L2", "工段\n实际"),
        ("第3至4行", 161),
        ("第 13 笔", 35),
        ("正文第 8 段", 12),
    )
    draft["reference_flow"] = {"quantity": 1390.25, "ref": "s-actual#L2"}
    assert not cell_evidence.check_cells(p, draft, meta)
    draft["reference_flow"]["ref"] = "s-actual#L3"
    draft["data"]["items"].extend(
        claims(
            ("L2", 390.25),
            ("第3行", 16),
            ("L4", "库存未登记"),
            ("L5", 0),
            ("L2-L1", 1390.25),
        )["data"]["items"]
    )
    errors = cell_evidence.check_cells(p, draft, meta)
    assert len(errors) == 6
    assert {e["code"] for e in errors} == {"text_evidence"}
    assert errors[0]["path"] == "/reference_flow/ref"


def test_bound_only_and_no_file_paths_in_errors(tmp_path):
    p, meta, _ = stage(tmp_path, b"water 16")

    def inspect(project, sid):
        return text_evidence.locate(project, meta, sid, line=1)

    for scope, sid in (
        (Project(tmp_path, "pilot"), "s-actual"),
        (p, "../other"),
        (p, "S1"),
        (Project(tmp_path, "other", workspace=True), "s-actual"),
    ):
        with pytest.raises(ValueError) as e:
            inspect(scope, sid)
        assert str(tmp_path) not in str(e.value)
    path = p._file("sources/s-actual/raw")
    other = tmp_path / "elsewhere"
    path.rename(other)
    meta["sources"][0]["path"] = str(other)
    path.symlink_to(other)
    with pytest.raises(ValueError):
        inspect(p, "s-actual")
    path.unlink()
    path.write_bytes(b"water 16 changed")
    with pytest.raises(ValueError, match="变化"):
        inspect(p, "s-actual")
    assert cell_evidence.check_cells(p, claims(("L1", 16)), meta)


def test_copy_only_unambiguous_literal_cells_from_bound_xlsx(tmp_path):
    x = Workbook()
    x.active.title = "A's sheet"
    x.active.append(["重读", 0, 0.25, False, "=C1*100", date(2023, 4, 3), "  "])
    stream = BytesIO()
    x.save(stream)
    p, meta, _ = stage(tmp_path, stream.getvalue())

    def read(address):
        return cell_evidence.read_cell(p, meta, "s-actual", address)

    assert read("'A''s sheet'!$A$1") == "重读"
    assert read("A's sheet!B1") == 0
    assert read("A's sheet!C1") == 0.25
    for loc in ("D1", "E1", "F1", "G1", "A2", "B1:C1", "A1048577", "XFE1"):
        with pytest.raises(ValueError):
            read("A's sheet!" + loc)
    with pytest.raises(ValueError):
        read("other!B1")
    with pytest.raises(ValueError):
        text_evidence.locate(p, meta, "s-actual", line=1)
    with pytest.raises(ValueError):
        cell_evidence.read_cell(p, {}, "s-actual", "A's sheet!B1")
    p._file("sources/s-actual/raw").write_bytes(b"changed")
    with pytest.raises(ValueError):
        read("A's sheet!B1")


@pytest.mark.parametrize("raw", [b"%PDF-1.7\nsample", b"\0binary", b""])
def test_text_lookup_does_not_bypass_independent_readers(tmp_path, raw):
    p, meta, _ = stage(tmp_path, raw)
    with pytest.raises(ValueError):
        text_evidence.locate(p, meta, "s-actual", line=1)
    with pytest.raises(ValueError):
        cell_evidence.read_cell(p, meta, "s-actual", "Q!A1")


def test_calculation_sources_are_also_checked_across_files(tmp_path):
    p, meta, _ = stage(tmp_path, "日报\r\n进料 81.7 g\n余量 3 g\n".encode())
    x = Workbook()
    x.active.append([31, 74.8, 20])
    stream = BytesIO()
    x.save(stream)
    dest = p._file("sources/journal/raw")
    dest.parent.mkdir()
    dest.write_bytes(stream.getvalue())
    meta["sources"].append(
        dict(id="journal", sha256=hashlib.sha256(dest.read_bytes()).hexdigest())
    )
    operands = [
        dict(quantity=81.7, ref="s-actual#第2行 进料 81.7 g"),
        dict(quantity=3, ref="s-actual#L3"),
        dict(quantity=74.8, ref="journal#Sheet!B1"),
        dict(quantity=103, ref="inventory#/data/items/13"),
        dict(quantity=112, ref="s-actual#第 1 笔"),
        dict(quantity=99, ref="s-actual#L2", calculation_id="calc_previous"),
        dict(quantity=99, ref="journal#Sheet!B1", item_id="upstream"),
    ]
    records = {"calc_example": {"inputs": operands}}
    assert not cell_evidence.check_calculation_inputs(p, meta, records)
    operands[0]["ref"] = "s-actual#第3行 进料 81.7 g"
    operands[2]["ref"] = "journal#Sheet!A1"
    errors = cell_evidence.check_calculation_inputs(p, meta, records)
    assert {(x["path"], x["code"]) for x in errors} == {
        ("/calculations/calc_example/inputs/0/ref", "text_evidence"),
        ("/calculations/calc_example/inputs/2/ref", "cell_evidence"),
    }
