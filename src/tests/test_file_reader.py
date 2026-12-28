"""Exercise the external reader using only short, in-memory synthetic files."""

import asyncio
import base64
import hashlib
import json
import os
import sys
from io import BytesIO
from pathlib import Path

import pytest
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client
from PIL import Image
from pypdf import PdfWriter
from pypdf.generic import (
    DecodedStreamObject,
    DictionaryObject,
    NameObject,
    NumberObject,
)

from harness.tools._adapter import load_plugin
from harness.tools.file_reader import main as reader


def document(text="Meter 17 kWh", *, encrypted=False):
    """Mixed text and raster, then a page without text."""
    writer = PdfWriter()
    page = writer.add_blank_page(width=120, height=120)
    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )
    image = DecodedStreamObject()
    image.update(
        {
            NameObject("/Type"): NameObject("/XObject"),
            NameObject("/Subtype"): NameObject("/Image"),
            NameObject("/ColorSpace"): NameObject("/DeviceRGB"),
            NameObject("/Width"): NumberObject(1),
            NameObject("/Height"): NumberObject(1),
            NameObject("/BitsPerComponent"): NumberObject(8),
        }
    )
    image.set_data(bytes([255, 0, 0]))
    page[NameObject("/Resources")] = DictionaryObject(
        {
            NameObject("/Font"): DictionaryObject({NameObject("/F1"): font}),
            NameObject("/XObject"): DictionaryObject(
                {NameObject("/I"): writer._add_object(image)}
            ),
        }
    )
    content = DecodedStreamObject()
    content.set_data(
        f"BT /F1 10 Tf 5 60 Td ({text}) Tj ET q 20 0 0 20 10 10 cm /I Do Q".encode()
    )
    page[NameObject("/Contents")] = writer._add_object(content)
    writer.add_blank_page(width=120, height=120)
    if encrypted:
        writer.encrypt("sample")
    buf = BytesIO()
    writer.write(buf)
    return buf.getvalue()


@pytest.fixture
def bind(tmp_path, monkeypatch):
    def put(data):
        path = tmp_path / "sources" / "s-long-id" / "raw"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        manifest = tmp_path / "reader.json"
        manifest.write_text(
            json.dumps(
                {
                    "workspace": str(tmp_path),
                    "sources": [
                        {
                            "id": "s-long-id",
                            "alias": "S1",
                            "name": "arbitrary",
                            "sha256": hashlib.sha256(data).hexdigest(),
                        }
                    ],
                }
            )
        )
        monkeypatch.setenv("LCA_READER_MANIFEST", str(manifest))
        return path

    return put


def read(name="pdf_read", **args):
    response = reader.call(name, {"source": "S1", **args})
    assert not response.is_error
    text = response.content[0].text
    assert len(text.encode()) <= 16384
    return json.loads(text)


def test_pdf_pages_and_search(bind):
    bind(document())
    first = read(source="s-long-id", layout=True)
    assert first["pages"] == 2 and first["next_page"] == 2
    assert first["has_images"] and "pdf_render" in first["warning"]
    assert first["layout"] and "Meter 17" in first["text"]
    blank = read(page=2)
    assert not blank["text"].strip() and "无可提取文字" in blank["warning"]
    assert blank["next_page"] is None
    hit = read("pdf_search", query="KWH")["hits"][0]
    assert hit["ref"] == "s-long-id#p.1"
    assert read(offset=hit["offset"])["text"].startswith("kWh")
    assert not read("pdf_search", query=".*")["hits"]


def test_text_and_search_continuation(bind, monkeypatch):
    bind(document('reading "' * 80))
    reference = read()["text"]
    monkeypatch.setattr(reader, "_MAX_TEXT", 550)
    chunk = read()
    assert chunk["next_page"] == 1
    text = chunk["text"]
    while chunk["next_offset"] is not None:
        chunk = read(offset=chunk["next_offset"])
        text += chunk["text"]
    assert text == reference and chunk["next_page"] == 2
    monkeypatch.setattr(reader, "_MAX_TEXT", 16384)
    monkeypatch.setattr(reader, "_SEARCH_PAGES", 1)
    page, offset = 1, 0
    hits = []
    while page:
        response = read("pdf_search", query="reading", page=page, offset=offset)
        hits.extend((hit["page"], hit["offset"]) for hit in response["hits"])
        page, offset = response["next_page"], response["next_offset"]
    assert len(hits) == len(set(hits)) == 80


def test_only_bound_unchanged_files(bind, tmp_path, monkeypatch):
    pdf = document()
    path = bind(pdf)
    for args in [
        {"source": "s"},
        {"source": "../s-long-id"},
        {"source": "S1", "path": "other"},
        {"source": "S1", "page": 0},
        {"source": "S1", "page": 3},
        {"source": "S1", "offset": -1},
    ]:
        assert reader.call("pdf_read", args).is_error
    path.write_bytes(pdf + b"changed")
    assert reader.call("pdf_search", {"source": "S1", "query": "Meter"}).is_error
    outside = tmp_path / "unbound"
    outside.write_bytes(pdf)
    path.unlink()
    path.symlink_to(outside)
    assert reader.call("pdf_render", {"source": "S1"}).is_error
    path.unlink()
    bind(pdf)
    monkeypatch.delenv("LCA_READER_MANIFEST")
    assert reader.call("pdf_read", {"source": "S1"}).is_error


def test_budget_and_unreadable_materials(bind, monkeypatch):
    for data in [b"abc", document(encrypted=True)]:
        bind(data)
        assert reader.call("pdf_read", {"source": "S1"}).is_error
    bind(document())
    monkeypatch.setattr(reader, "_MAX_FILE", 100)
    assert reader.call("pdf_render", {"source": "S1"}).is_error


def test_stdio_reader_delivers_image_as_image(bind):
    bind(document())
    plugin = load_plugin(Path(__file__).resolve().parents[2], "file_reader")
    server = plugin.mcp_servers[0]
    params = StdioServerParameters(
        command=sys.executable,
        args=server.args[2:],
        env={"LCA_READER_MANIFEST": os.environ["LCA_READER_MANIFEST"]},
    )

    async def run():
        async with stdio_client(params) as streams, ClientSession(*streams) as client:
            await client.initialize()
            tools = (await client.list_tools()).tools
            assert {t.name for t in tools} == set(server.permissions.readonly_tools)
            assert all(t.annotations.read_only_hint for t in tools)
            for tool in tools:
                assert tool.input_schema["properties"]["source"]["enum"] == [
                    "S1",
                    "s-long-id",
                ]
            result = await client.call_tool("pdf_render", {"source": "S1", "page": 1})
            assert not result.is_error
            metadata, picture = result.content
            assert picture.type == "image" and picture.mime_type == "image/jpeg"
            assert json.loads(metadata.text)["ref"] == "s-long-id#p.1"
            with Image.open(BytesIO(base64.b64decode(picture.data))) as img:
                assert max(img.size) <= 1800
                assert img.getpixel((img.width // 6, img.height * 5 // 6))[0] > 200
                assert img.getpixel((img.width // 6, img.height * 5 // 6))[1] < 60

    asyncio.run(run())
