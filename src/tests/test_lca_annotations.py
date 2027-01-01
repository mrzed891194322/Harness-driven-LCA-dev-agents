import json
import re
import shutil
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.lca import annotations
from backend.lca.api import router
from backend.lca.planning import Plan, resolve
from backend.lca.runner import Runner
from backend.lca.storage import Project, atomic_json, load_json

ROOT = Path(__file__).resolve().parents[2]
URL = "/api/lca/projects/case"


@pytest.fixture
def root(tmp_path):
    shutil.copytree(
        ROOT / "harness",
        tmp_path / "harness",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    return tmp_path


def client(root, driver=None):
    app = FastAPI()
    app.include_router(router(root, driver=driver))
    return TestClient(app)


def upload(api, raw, name, note=""):
    response = api.post(
        URL + "/sources", params={"name": name, "note": note}, content=raw
    )
    assert response.status_code == 200, response.text
    return response.json()["id"]


def annotate(api, sid, note):
    return api.put(f"{URL}/sources/{sid}/note", json={"note": note})


def generated(root, pid="case"):
    folder = root / ".local/projects" / pid / "sources"
    return [
        (load_json(path), path.with_name("raw").read_text("utf-8"))
        for path in sorted(folder.glob("*/info.json"))
        if load_json(path).get("kind") == annotations.KIND
    ]


def request(*ids, **extra):
    return dict(
        workflow="foreground",
        fields={"product": "合成产品", "basis": "1 kg"},
        source_ids=list(ids),
        **extra,
    )


def test_save_edit_clear_and_preserve_legacy_annotations(root):
    api = client(root)
    a = upload(api, b"first", "same [name].txt", "旧注释\n第二行")
    b = upload(api, b"second", "same [name].txt")
    other = Project(root, "other")

    response = annotate(api, b, "只读取表格")
    assert response.status_code == 200, response.text
    docs = generated(root)
    assert len(docs) == 1
    info, content = docs[0]
    assert info["name"] == "用户注释.md"
    assert f"(source:{a})" in content and f"(source:{b})" in content
    assert "> 旧注释\n> 第二行" in content
    assert "只读取表格" in content
    assert [s["id"] for s in api.get(URL).json()["sources"]] == sorted([a, b])

    assert annotate(api, a, "修改后的注释").is_success
    content = generated(root)[0][1]
    assert "修改后的注释" in content and "旧注释" not in content

    assert annotate(api, a, "").is_success
    content = generated(root)[0][1]
    assert a not in content and b in content

    assert annotate(api, generated(root)[0][0]["id"], "递归").status_code == 400
    assert annotate(api, "s-missing", "无").status_code == 404
    assert api.put(f"{URL}/sources/{b}/note", json={"note": 3}).status_code == 422
    assert generated(root, other.path.name) == []

    assert annotate(api, b, "  ").is_success
    assert generated(root) == []
    assert all(not s["note"] for s in api.get(URL).json()["sources"])
    archive = Project(root, "case")
    assert (archive.path / "sources" / a / "raw").read_bytes() == b"first"


def test_run_and_resume_read_only_available_annotations(root):
    seen = []

    def driver(name, prompt, call):
        match = re.search(r'read\(source="(user-annotations-[a-f0-9]+)"\)', prompt)
        assert match, prompt
        aid = match.group(1)
        result = call("read", source=aid)
        assert result["ok"], result
        seen.append(result["text"])
        assert str(root) not in prompt
        assert not call("read", source=hidden)["ok"]
        assert call("pause", reason="等待补充资料")["ok"]

    api = client(root, driver)
    selected = upload(api, b"selected", "selected.txt", "仅提取质量")
    hidden = upload(api, b"hidden", "hidden.txt", "隐藏文件的注释")
    extra = upload(api, b"extra", "extra.pdf", "补充文件注释")
    other_work = root / "workspace/projects/other"
    other_work.mkdir(parents=True)
    (other_work / "keep").write_text("keep")

    req = request(selected)
    preview = api.post(URL + "/preview", json=req)
    assert preview.is_success, preview.text
    assert all(
        "用户注释 Markdown" in role["prompt"]
        for node in preview.json()["nodes"]
        for role in node["agents"].values()
    )

    runner = Runner(root, "case", driver=driver)
    first = runner.launch(Plan(**req, token=preview.json()["token"]), background=False)
    assert first["status"] == "waiting_input", first
    assert "仅提取质量" in seen[-1]
    assert hidden not in seen[-1] and "隐藏文件的注释" not in seen[-1]
    assert extra not in seen[-1]

    first_task = load_json(runner.path / first["id"] / "plan.json")
    first_doc = first_task["annotations"]
    assert [s["id"] for s in first_task["sources"]] == [selected]
    work = root / "workspace/projects/case"
    assert sorted(p.name for p in (work / "sources").iterdir()) == sorted(
        [selected, first_doc["id"]]
    )
    assert (root / ".local/projects/case/sources" / first_doc["id"] / "raw").is_file()

    assert annotate(api, selected, "修改后仅提取体积").is_success
    stale = api.post(URL + "/start", json={**req, "token": preview.json()["token"]})
    assert stale.status_code == 400

    resumed = runner.launch(source_ids=[extra], background=False)
    assert resumed["status"] == "waiting_input", resumed
    assert resumed["id"] != first["id"]
    assert "修改后仅提取体积" in seen[-1]
    assert "补充文件注释" in seen[-1]
    assert "隐藏文件的注释" not in seen[-1]
    assert "仅提取质量" not in seen[-1].replace("修改后仅提取体积", "")
    resumed_task = load_json(runner.path / resumed["id"] / "plan.json")
    assert [s["id"] for s in resumed_task["sources"]] == [selected, extra]
    for node in resumed_task["nodes"]:
        for role in node["agents"].values():
            assert role["prompt"].count(annotations.PROMPT_PREFIX) == 1
            assert resumed_task["annotations"]["id"] in role["prompt"]

    # Historical run documents remain available.
    assert (root / ".local/projects/case/sources" / first_doc["id"] / "raw").read_text(
        "utf-8"
    ) == re.sub(r"(^|[\r\n])L[0-9]+: ", r"\1", seen[0])
    assert (other_work / "keep").read_text() == "keep"

    assert annotate(api, selected, "").is_success
    assert annotate(api, extra, "").is_success

    def cleared(name, prompt, call):
        assert annotations.PROMPT_PREFIX not in prompt
        assert not call("read", source=resumed_task["annotations"]["id"])["ok"]
        assert call("pause", reason="等待补充资料")["ok"]

    final = Runner(root, "case", driver=cleared).launch(background=False)
    assert final["status"] == "waiting_input", final
    assert "annotations" not in load_json(runner.path / final["id"] / "plan.json")


def test_all_sources_and_generated_document_cannot_be_primary(root):
    api = client(root)
    inventory = {
        "id": "foreground",
        "type": "foreground@4",
        "reference_flow": {"name": "水", "quantity": 1, "unit": "kg"},
        "context": {},
        "coverage": "partial",
        "gaps": ["合成测试缺口"],
        "data": {
            "items": [
                {
                    "id": "I17",
                    "role": "flow",
                    "flow": "水",
                    "process": "P1",
                    "scenario": "S1",
                    "direction": "output",
                    "exchange": "waste",
                    "kind": "waste",
                    "quantity": 20,
                    "unit": "kg",
                    "basis": "B1",
                    "state": "known",
                    "trace": [
                        {
                            "fields": ["quantity"],
                            "origin": "source",
                            "actor": "normalize",
                            "raw": {"value": 20, "unit": "kg"},
                            "ref": "external#C17",
                        }
                    ],
                }
            ]
        },
    }
    primary = upload(
        api, json.dumps(inventory).encode(), "inventory.json", "主清单说明"
    )
    evidence = upload(api, b"evidence", "evidence.txt")
    p = Project(root, "case")
    aid = generated(root)[0][0]["id"]

    mapping = dict(
        workflow="mapping",
        fields={"database": "test"},
        source_ids=[primary],
        all_sources=True,
    )
    task = resolve(root, p, Plan(**mapping))
    assert [s["id"] for s in task["sources"]] == [primary, evidence]
    assert {"inventory", "baseline"}.isdisjoint(task)
    assert load_json(Path(task["sources"][0]["path"])) == inventory
    assert task["annotations"]["id"] == aid

    for ids in ([aid], [aid, primary]):
        response = api.post(URL + "/preview", json={**mapping, "source_ids": ids})
        assert response.status_code == 400

    # Legacy notes saved before generated documents existed are included at launch.
    meta = p.path / "sources" / evidence / "info.json"
    info = load_json(meta)
    info["note"] = "历史备注"
    atomic_json(meta, info)
    shutil.rmtree(p.path / "sources" / aid)

    def driver(name, prompt, call):
        aid_match = re.search(r'read\(source="(user-annotations-[a-f0-9]+)"\)', prompt)
        assert aid_match
        assert "历史备注" in call("read", source=aid_match.group(1))["text"]
        assert call("pause", reason="等待补充资料")["ok"]

    runner = Runner(root, "case", driver=driver)
    body = Plan(**request(primary, evidence))
    state = runner.launch(
        body.model_copy(update={"token": resolve(root, p, body)["token"]}),
        background=False,
    )
    assert state["status"] == "waiting_input", state
    assert len(generated(root)) == 1
