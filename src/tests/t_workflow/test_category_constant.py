"""Host category follows only the repository settings, never checkout or environment."""

from __future__ import annotations

import re

import pytest

from harness.tools.shared.control_openlca import category
from tests.conftest import PROJECT_ROOT as REPO

CAT = "202606-harness-agent-LCA"
USERS = [
    "harness/tools/control_openlca/main.py",
    "harness/tools/shared/control_openlca/cleanup_service.py",
]


def test_category_follows_config(tmp_path, monkeypatch):
    config = tmp_path / "config.toml"
    monkeypatch.setattr(category, "_CONFIG", config)
    monkeypatch.setenv("OPENLCA_PROJECT_CATEGORY", "untrusted")
    for name in ("test A", "LCI/project"):
        config.write_text(f'[openlca]\nproject_category="{name}"', encoding="utf8")
        assert category.locked_category() == name
        assert category.locked_category(name + "/fg") == name + "/fg"
        for outside in ("elsewhere", name + "-foreign", "untrusted", name + "/../bg"):
            with pytest.raises(ValueError):
                category.locked_category(outside)


@pytest.mark.parametrize(
    "bad",
    [
        None,
        "",
        " ",
        ".",
        "..",
        "/foo",
        "a//b",
        "a/",
        "a\\b",
        "a/../b",
        "a/.",
        "a/ b",
        "a\nb",
        7,
    ],
)
def test_invalid_category_blocks_writes(bad, tmp_path, monkeypatch):
    config = tmp_path / "config.toml"
    monkeypatch.setattr(category, "_CONFIG", config)
    with pytest.raises(ValueError):
        category.locked_category()
    content = "[openlca]\n"
    if bad is not None:
        content += f"project_category={bad!r}"
    config.write_text(content, encoding="utf8")
    with pytest.raises(ValueError):
        category.locked_category()


def test_no_folder_name_derivation_left():
    for rel in USERS:
        text = (REPO / rel).read_text(encoding="utf-8")
        assert "locked_category" in text, rel
        assert not re.search(r"(PROJECT_ROOT|ROOT|root|parent)\.name", text), rel
        assert f'"{CAT}"' not in text, f"{rel} hardcodes the category"
