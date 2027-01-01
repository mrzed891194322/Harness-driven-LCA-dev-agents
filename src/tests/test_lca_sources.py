import hashlib
import re
from io import BytesIO
from zipfile import ZipFile

import pytest
from openpyxl import Workbook

from backend.lca.sources import read_source


def source(tmp_path, raw: bytes):
    path = tmp_path / "raw"
    path.write_bytes(raw)
    return {
        "id": "S1",
        "path": str(path),
        "name": "任意来源.unknown",
        "sha256": hashlib.sha256(raw).hexdigest(),
        "note": "原始数据",
    }


@pytest.mark.parametrize("encoding", ["utf-8", "utf-16", "gb18030"])
def test_free_text_and_tables_paginate_without_dropping_characters(tmp_path, encoding):
    text = "台账\n项目,用量\n自来水,135 L\n污泥,20 kg\n"
    evidence = source(tmp_path, text.encode(encoding))
    assert read_source(evidence)["text"] == "".join(
        f"L{n}: {line}" for n, line in enumerate(text.splitlines(keepends=True), 1)
    )
    page = read_source(evidence, limit=5)
    assert page["supported"] and page["name"] == evidence["name"]
    chunks = re.sub(r"(^|[\r\n])L[0-9]+: ", r"\1", page["text"])
    while page["next_offset"] is not None:
        page = read_source(evidence, offset=page["next_offset"], limit=5)
        chunks += re.sub(r"(^|[\r\n])L[0-9]+: ", r"\1", page["text"])
    assert chunks == text
    assert page["total"] == len(text)


def test_single_cell_or_multiple_sheets_with_coordinates_formula_and_cache(tmp_path):
    data = BytesIO()
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "原始物耗"
    sheet["C17"] = "20 kg"
    workbook.save(data)
    one = read_source(source(tmp_path, data.getvalue()))
    assert one["format"] == "xlsx" and "原始物耗!C17" in one["text"]
    sheet["B17"] = "污泥"
    second = workbook.create_sheet("能耗")
    second["C2"] = 5
    second["D2"] = "=C2*3"
    data = BytesIO()
    workbook.save(data)
    # A cached calculation supplied by the uploaded workbook, not calculated by us.
    modified = BytesIO()
    with ZipFile(data) as origin, ZipFile(modified, "w") as archive:
        for name in origin.namelist():
            content = origin.read(name)
            if name == "xl/worksheets/sheet2.xml":
                for blank in (b"<v />", b"<v/>", b"<v></v>"):
                    content = content.replace(blank, b"<v>12</v>")
            archive.writestr(name, content)
    page = read_source(source(tmp_path, modified.getvalue()))
    for part in (
        "原始物耗!B17",
        "原始物耗!C17",
        "污泥",
        "20 kg",
        "能耗!C2",
        "能耗!D2",
        "=C2*3",
        "cached=12",
    ):
        assert part in page["text"]
    assert (tmp_path / "raw").read_bytes() == modified.getvalue()


def test_word_paragraph_runs_and_table_text_and_unsafe_dtd(tmp_path):
    xml = """<w:document xmlns:w="urn:word">
    <w:body><w:p><w:r><w:t>污泥</w:t><w:tab/><w:t>20 kg</w:t></w:r></w:p>
    <w:tbl><w:tr><w:tc><w:p><w:r><w:t>45 kWh</w:t></w:r></w:p></w:tc></w:tr></w:tbl>
    </w:body></w:document>"""

    def word(s):
        raw = BytesIO()
        with ZipFile(raw, "w") as archive:
            archive.writestr("word/document.xml", s)
        return read_source(source(tmp_path, raw.getvalue()))

    page = word(xml)
    assert page["format"] == "docx"
    assert "document.xml#P1] 污泥\t20 kg" in page["text"]
    assert "document.xml#P2] 45 kWh" in page["text"]
    assert not word("<!DOCTYPE doc>" + xml)["supported"]


def test_pdf_needs_independent_reader_even_when_text_is_present(tmp_path):
    evidence = source(tmp_path, b"%PDF-1.7\nnot a text dump")
    result = read_source(evidence)
    assert result["format"] == "pdf" and not result["supported"]
    assert "file_reader" in result["text"] and "%PDF" not in result["text"]


def test_unknown_binary_preserved_and_changed_input_rejected(tmp_path):
    raw = b"\xff\x88\x00\x00"
    evidence = source(tmp_path, raw)
    result = read_source(evidence)
    assert not result["supported"] and "原件" in result["text"]
    assert (tmp_path / "raw").read_bytes() == raw
    (tmp_path / "raw").write_text("edited")
    with pytest.raises(ValueError, match="变化"):
        read_source(evidence)
