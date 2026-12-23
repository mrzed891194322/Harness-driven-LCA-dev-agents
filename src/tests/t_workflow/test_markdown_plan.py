"""Run the real plan API and four nodes using only a temporary workspace."""
import shutil
from pathlib import Path

from fastapi.testclient import TestClient

import backend.api.app as api
from backend.workflow.service import WorkflowService
from tests.t_workflow.conftest import REPO
from tests.t_workflow.fake_driver import FakeDriver
from tests.t_workflow.lca_content import lca_content


def test_markdown_plan_roundtrip(monkeypatch, lca_root: Path):
    root = lca_root
    shutil.copytree(REPO / "harness/plan-templates", root / "harness/plan-templates")
    driver = FakeDriver(root, content=lca_content(root))
    svc = WorkflowService(root, driver_factory=lambda _: driver)
    monkeypatch.setattr(api, "PROJECT_ROOT", root)
    monkeypatch.setattr(api, "_workflow_service", svc)
    client = TestClient(api.app)
    template = client.get("/api/plan/template")
    assert template.status_code == 200 and "text/markdown" in template.headers["content-type"]
    assert "参考流" in template.text and "截断" in template.text and "基准情景" in template.text
    assert client.get("/api/plan").json()["content"] == ""
    md = "# 自定标题\n\ntime: a: b\n|A|B|\n|---|---|\n|1|2|\n\n~~~\nno: schema\n~~~\n"
    upload = client.post("/api/plan/import", files={"file": ("custom.MD", md.encode(), "text/markdown")})
    assert upload.status_code == 200, upload.text
    assert client.get("/api/plan").json()["content"] == md
    assert client.post("/api/plan/import", files={"file": ("other.md", b"other")}).status_code == 409
    assert client.post("/api/plan/import", files={"file": ("invalid.md", b"\xff")}).status_code == 400
    draft = md + "无固定章节要求"
    old = root / "workspace/input/plan/main_plan.yaml"
    old.parent.mkdir(parents=True)
    old.write_text("stale-plan")
    body = {"plan": draft, "workflow": "full-lca"}
    preview = client.post("/api/workflow/preview", json=body).json()
    assert len(preview["nodes"]) == 4
    model = preview["nodes"][1]["agents"][0]["user"]
    assert "model-validation.schema.json" in model and "mapping.schema.json" in model
    analysis = preview["nodes"][2]["agents"][0]["user"]
    assert all(f"{name}.schema.json" in analysis for name in ("calculation-plan", "results", "analysis"))
    assert "可回溯的上游节点" in analysis and "lca-mapping" in analysis
    for node in preview["nodes"]:
        for agent in node["agents"]:
            assert draft in agent["user"] and "stale-plan" not in agent["user"]
    assert client.get("/api/plan").json()["content"] == md
    assert client.put("/api/plan", json={"content": draft}).json()["content"] == draft
    assert client.post("/api/workflow/start", json={**body, "plan": " "}).status_code == 400
    assert client.post("/api/workflow/start", json=body).status_code == 200
    svc.wait(15)
    assert svc.status()["status"] == "completed", svc.status()
    assert (root / "workspace/input/plan/main_plan.md").read_text() == draft
    assert not old.exists()
    assert driver.prompts and all(draft in msg for msg in driver.prompts)
    assert [w["id"] for w in client.get("/api/workflow/workflows").json()["workflows"]] == ["full-lca"]
