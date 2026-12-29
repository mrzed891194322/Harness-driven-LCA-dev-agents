"""Only explicit study constraints and current provider receipts govern accounting."""

import shutil

import pytest

from backend.lca import mapping_receipts
from backend.lca.runner import Runner
from backend.lca.storage import atomic_json, load_json
from tests.test_lca_workflow import ROOT, URL, client, execute, revise, upload
from tests.test_mapping_actions import ALT, PRIMARY, direct, ok
from tests.test_mapping_actions import choose as legacy_selection
from tests.test_mapping_shortcuts import choose, record

pytest_plugins = ["tests.test_mapping_shortcuts"]


def provider_type(control, receipt, value):
    path = mapping_receipts.directory(control.project, "trial") / (receipt + ".json")
    atomic_json(path, {**load_json(path), "process_type": value})


def test_process_type_survives_preview_and_restart(tmp_path):
    shutil.copytree(
        ROOT / "harness",
        tmp_path / "harness",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    visits = []

    def driver(name, prompt, call):
        visits.append(name)
        draft = call("read")["data"]
        assert draft["context"]["process_type"] == "UNIT_PROCESS"
        if len(visits) == 1:
            assert call("pause", reason="缺资料")["ok"]
            return
        draft.update(
            coverage="no_data", gaps=["未见用量"], evidence=[sid + "#L1 仅封面"]
        )
        revise(call, draft)
        assert call("deliver")["accepted"]

    api = client(tmp_path, driver)
    sid = upload(api, b"cover", "fragment.txt")
    fields = dict(database="custom database", process_type="other")
    request = dict(workflow="mapping", source_ids=[sid], fields=fields)
    assert api.post(URL + "/preview", json=request).status_code == 400
    fields["process_type"] = "LCI_RESULT"
    preview = api.post(URL + "/preview", json=request).json()
    assert "LCI_RESULT" in preview["nodes"][0]["agents"]["editor"]["prompt"]
    token = preview["token"]
    fields["process_type"] = "UNIT_PROCESS"
    assert api.post(URL + "/start", json={**request, "token": token}).status_code == 400
    assert execute(api, request)["status"] == "waiting_input"
    resumed = Runner(tmp_path, "case", driver=driver).launch(
        notes="无补充", background=False
    )
    assert resumed["status"] == "committed", resumed
    metadata = api.get(URL).json()["history"]["mapping"][0]["metadata"]
    assert metadata["process_type"] == "UNIT_PROCESS"


@pytest.mark.parametrize(
    "required,actual",
    [
        ("UNIT_PROCESS", "LCI_RESULT"),
        ("LCI_RESULT", "UNIT_PROCESS"),
        ("UNIT_PROCESS", None),
    ],
)
def test_mixed_receipts_block_only_conflicting_ready_rows(editor, required, actual):
    editor.spec["metadata"]["process_type"] = required
    if actual:
        provider_type(editor, PRIMARY, actual)
    provider_type(editor, ALT, required)
    before = ok(editor, "read")
    reply = editor.call("map_item", **direct())
    assert not reply["ok"] and required in reply["error"]
    assert ok(editor, "read") == before
    assert ok(editor, "map_item", **direct(hold=True))["status"] == "held"
    power = dict(source="S2", cell="Utility!C4", unit="kWh")
    ok(
        editor,
        "map_item",
        flow="power",
        observations=[power],
        **legacy_selection(id="energy", provider_receipt_id=ALT),
    )
    ok(editor, "map_summary", database_status="available", gaps=["质量流待核"])
    receipt = ok(editor, "deliver")["receipt"]
    assert [row["id"] for row in receipt["accounting"]] == ["energy"]


def test_candidates_and_held_survive_but_generic_edit_cannot_override_plan(author):
    author.spec["metadata"]["process_type"] = "UNIT_PROCESS"
    provider_type(author, PRIMARY, "LCI_RESULT")
    record(author)
    ok(author, "map_candidates", id="filled", receipt=PRIMARY, reason="same flow")
    before = ok(author, "read")
    assert "UNIT_PROCESS" in author.call("map_select", **choose())["error"]
    assert ok(author, "read") == before
    assert ok(author, "map_select", **choose(hold=True))["status"] == "held"
    ok(author, "map_summary")
    draft = ok(author, "read")["data"]
    draft["context"].update(process_type="LCI_RESULT", database_status="available")
    draft["data"]["items"][0]["adoption"]["status"] = "ready"
    revise(author.call, draft)
    assert not author.call("map_summary")["ok"]
    assert not ok(author, "validate")["valid"]
    refusal = author.call("deliver")
    assert not refusal["accepted"] and refusal["errors"][0]["code"] == "process_type"
    ok(author, "read")
    ok(author, "map_select", **choose(hold=True, replace=True))
    ok(author, "map_summary")
    assert ok(author, "deliver")["receipt"]["accounting"] == []


def test_no_inference_from_database_label(author):
    provider_type(author, PRIMARY, "LCI_RESULT")
    draft = ok(author, "read")["data"]
    draft["context"]["database"] = "custom UNIT_PROCESS only"
    revise(author.call, draft)
    record(author)
    ok(author, "map_select", **choose())
    assert ok(author, "map_summary")["ready"] == 1
    assert len(ok(author, "deliver")["receipt"]["accounting"]) == 1
