"""Project display names stay on the archive and do not change project IDs."""

from __future__ import annotations

import shutil
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.lca.api import router

ROOT = Path(__file__).resolve().parents[2]


def client(root):
    app = FastAPI()
    app.include_router(router(root))
    return TestClient(app)


def test_project_name_is_saved_listed_and_kept_off_other_projects(tmp_path):
    shutil.copytree(ROOT / "harness", tmp_path / "harness", ignore=shutil.ignore_patterns("__pycache__"))
    other = tmp_path / ".local/projects/other"
    other.mkdir(parents=True)
    (other / "keep.txt").write_text("keep", encoding="utf-8")

    with client(tmp_path) as api:
        empty = api.get("/api/lca/projects/study")
        assert empty.status_code == 200
        assert empty.json()["name"] == ""

        saved = api.put("/api/lca/projects/study/name", json={"name": "  废水处理  "})
        assert saved.status_code == 200, saved.text
        assert saved.json() == {"project_id": "study", "name": "废水处理"}
        assert api.get("/api/lca/projects/study").json()["name"] == "废水处理"

        catalog = api.get("/api/lca/catalog").json()
        assert "study" in catalog["projects"]
        assert catalog["project_names"]["study"] == "废水处理"
        assert "other" not in catalog["project_names"]
        assert (other / "keep.txt").read_text(encoding="utf-8") == "keep"
        assert not (other / "project.json").exists()

        cleared = api.put("/api/lca/projects/study/name", json={"name": "   "})
        assert cleared.status_code == 200
        assert cleared.json()["name"] == ""
        assert "study" not in api.get("/api/lca/catalog").json()["project_names"]


def test_invalid_project_name_is_rejected(tmp_path):
    shutil.copytree(ROOT / "harness", tmp_path / "harness", ignore=shutil.ignore_patterns("__pycache__"))
    with client(tmp_path) as api:
        too_long = api.put("/api/lca/projects/study/name", json={"name": "a" * 101})
        assert too_long.status_code == 422
        extra = api.put("/api/lca/projects/study/name", json={"name": "ok", "id": "study"})
        assert extra.status_code == 422
        newline = api.put("/api/lca/projects/study/name", json={"name": "一行\n二行"})
        assert newline.status_code == 400
        assert api.get("/api/lca/projects/study").json()["name"] == ""
