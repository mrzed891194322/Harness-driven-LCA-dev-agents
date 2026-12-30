"""Bound Office paragraph identities and no external relationship resolution."""

from io import BytesIO
from zipfile import ZipFile

import pytest

from backend.lca import cell_evidence, sources, text_evidence
from tests.test_text_evidence import claims, stage


def presentation(target="/ppt/slides/slide2.xml", mode="Internal"):
    raw = BytesIO()
    with ZipFile(raw, "w") as pkg:
        pkg.writestr(
            "ppt/presentation.xml",
            '<p:presentation xmlns:p="urn:p" xmlns:r="urn:rel"><p:sldIdLst>'
            '<p:sldId id="512" r:id="b"/><p:sldId id="256" r:id="a"/>'
            "</p:sldIdLst></p:presentation>",
        )
        pkg.writestr(
            "ppt/_rels/presentation.xml.rels",
            '<Relationships><Relationship Id="a" Type="urn:r/slide" Target="slides/slide1.xml"/>'
            f'<Relationship Id="b" Type="urn:r/slide" Target="{target}" TargetMode="{mode}"/>'
            "</Relationships>",
        )
        for n, label in enumerate(("一期", "二期"), 1):
            pkg.writestr(
                f"ppt/slides/slide{n}.xml",
                '<a:sld xmlns:a="urn:a"><a:p><a:r><a:t>月报</a:t></a:r></a:p>'
                f"<a:tbl><a:tc><a:p><a:r><a:t>{label}用量</a:t></a:r>"
                f"<a:r><a:t>{n * 7} kg</a:t></a:r></a:p></a:tc></a:tbl></a:sld>",
            )
    return raw.getvalue()


def test_presentation_order_table_runs_and_quote(tmp_path):
    project, meta, source = stage(tmp_path, presentation())
    page = sources.read_source(source)
    assert page["format"] == "pptx" and page["supported"]
    assert page["text"].splitlines() == [
        "[Slide1#P1] 月报",
        "[Slide1#P2] 二期用量14 kg",
        "[Slide2#P1] 月报",
        "[Slide2#P2] 一期用量7 kg",
    ]
    ref = text_evidence.locate(project, meta, source["id"], quote="用量14 kg", value=14)
    assert ref["ref"] == "s-actual#Slide1#P2"
    for quote, value in (("月报", None), ("二期", 2), ("Slide1#P1", None)):
        with pytest.raises(ValueError):
            text_evidence.locate(project, meta, source["id"], quote=quote, value=value)
    with pytest.raises(ValueError):
        text_evidence.locate(project, meta, source["id"], line=2)
    doc = claims(("Slide1#P2", 14), ("Slide2#P2", 7))
    assert cell_evidence.check_cells(project, doc, meta) == []
    invalid = claims(("Slide1#P2", 7), ("Slide3#P2", 7), ("Slide1#P1", 1), ("L1", 1))
    assert len(cell_evidence.check_cells(project, invalid, meta)) == 4


@pytest.mark.parametrize(
    "target,mode",
    [
        ("https://example.invalid/fake.xml", "External"),
        ("slides/slide2.xml", "External"),
        ("slides/../slide2.xml", "Internal"),
        ("slides/slide1.xml", "Internal"),
        ("slides/slide3.xml", "Internal"),
    ],
)
def test_unreadable_slide_aborts_whole_preview(tmp_path, target, mode):
    project, meta, source = stage(tmp_path, presentation(target, mode))
    assert not sources.read_source(source)["supported"]
    with pytest.raises(ValueError, match="核实"):
        text_evidence.locate(project, meta, source["id"], quote="月报")
    assert cell_evidence.check_cells(project, claims(("Slide1#P1", "月报")), meta)


def test_word_body_header_and_limits(tmp_path, monkeypatch):
    raw = BytesIO()
    with ZipFile(raw, "w") as pkg:
        for section, content in (
            ("word/document.xml", "回收 8 kg"),
            ("word/header1.xml", "日报"),
        ):
            pkg.writestr(
                section,
                f'<w:doc xmlns:w="urn:w"><w:p><w:t>{content}</w:t></w:p></w:doc>',
            )
    project, meta, source = stage(tmp_path, raw.getvalue())
    address = "word/document.xml#P1"
    assert (
        text_evidence.locate(project, meta, source["id"], quote="回收 8", value=8)[
            "ref"
        ]
        == "s-actual#" + address
    )
    valid = claims((address, 8), ("word/header1.xml#P1", "日报"))
    assert not cell_evidence.check_cells(project, valid, meta)
    assert cell_evidence.check_cells(project, claims(("word/header1.xml#P1", 8)), meta)
    monkeypatch.setattr(sources, "_MAX_OFFICE_EXPANSION", 1)
    assert not sources.read_source(source)["supported"]
    assert cell_evidence.check_cells(project, valid, meta)


def test_direct_line_entry_needs_a_bound_physical_line(tmp_path):
    sheet = BytesIO()
    with ZipFile(sheet, "w") as archive:
        archive.writestr("xl/workbook.xml", "<workbook/>")
    row = claims(("L1", 7))
    for binary in (b"%PDF-1.7\n7 kg", sheet.getvalue()):
        project, meta, _ = stage(tmp_path, binary)
        assert not cell_evidence.check_cells(project, row, meta)
        assert cell_evidence.check_cells(project, row, meta, strict_lines=True)
    project, meta, _ = stage(tmp_path, b"7 kg")
    assert not cell_evidence.check_cells(project, row, meta, strict_lines=True)
    project, meta, _ = stage(tmp_path, presentation())
    assert cell_evidence.check_cells(project, row, meta, strict_lines=True)
    assert not cell_evidence.check_cells(
        project, claims(("Slide2#P2", 7)), meta, strict_lines=True
    )
