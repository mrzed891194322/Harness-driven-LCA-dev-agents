"""contacts list/mapping forms and the light check_next exit check."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from backend.lca.control import Control, descriptors
from backend.lca.definitions import AgentFile, Catalog, contact_names, format_contacts
from backend.lca.planning import Plan, _assignment, preview, resolve
from backend.lca.runtime import run_node
from backend.lca.storage import Project

ROOT = Path(__file__).resolve().parents[2]
EDITOR_NOTES = {
    "calculator": "需要补算、单位换算或核对计量基准时，可用 workflow.send 委托核算。收到回复后核对结果，继续编制清单。",
    "reviewer": "初稿通过 schema.validate 后，首次交卷前须用 workflow.send 送审。本次任务收到过复核回复后，可自行决定是否再次送审。",
}
REVIEWER_NOTES = {
    "editor": "复核完成后先用 workflow.review 登记结论和依据，再用 workflow.send 回复具体问题和建议。",
    "calculator": "对换算或计算口径有疑问时，可用 workflow.send 委托独立验算。收到回复后结合原件完成复核。",
}


def test_contacts_accept_list_and_mapping_forms():
    base = {"task": "t", "tools": ["read"]}
    assert AgentFile.model_validate({**base, "contacts": ["a", "b"]}).contacts == ["a", "b"]
    mapped = AgentFile.model_validate({**base, "contacts": {"a": "说明", "b": ""}}).contacts
    assert mapped == {"a": "说明", "b": ""}
    assert contact_names(["a", "b"]) == contact_names(mapped) == ["a", "b"]
    with pytest.raises(ValidationError):
        AgentFile.model_validate({**base, "contacts": {"a": 3}})
    with pytest.raises(ValidationError):
        AgentFile.model_validate({**base, "contacts": "a"})


def test_format_contacts_is_shared_and_keeps_plain_lists_unchanged():
    assert format_contacts(["calculator", "reviewer"]) == "可联系：calculator, reviewer"
    assert format_contacts(["calculator", "reviewer"], True) == chr(10).join(["协作约定", "- calculator", "- reviewer"])
    text = format_contacts(EDITOR_NOTES, True)
    assert text.splitlines() == [
        "协作约定",
        "- calculator：" + EDITOR_NOTES["calculator"],
        "- reviewer：" + EDITOR_NOTES["reviewer"],
    ]
    assert format_contacts({"a": "", "b": "x"}) == "可联系：a, b：x"


def _foreground():
    catalog = Catalog(ROOT)
    node = catalog.nodes["foreground"]
    assigned = _assignment(
        ROOT, node, Plan(workflow="foreground"), schema=catalog.schemas[node.output]
    )
    return catalog, node, assigned


def test_opening_prompt_renders_contact_notes_and_check_hint():
    _, _, assigned = _foreground()
    editor = assigned["agents"]["editor"]
    assert "workflow.deliver 成功才算交付。" in editor["prompt"]
    assert "核对后用 workflow.deliver" not in editor["prompt"]
    assert "前先调用 workflow.check_next，之后改稿需重查。" in editor["prompt"]
    assert editor["contacts"] == EDITOR_NOTES
    assert format_contacts(EDITOR_NOTES, True) in editor["prompt"]
    assert "workflow.check_next" in editor["prompt"]
    assert "核对基准、出处和缺口再交卷" not in editor["prompt"]
    reviewer = assigned["agents"]["reviewer"]
    assert format_contacts(REVIEWER_NOTES, True) in reviewer["prompt"]
    calculator = assigned["agents"]["calculator"]
    assert "补算" in calculator["contacts"]["editor"]
    assert "保持原稿不变" in calculator["contacts"]["reviewer"]
    assert format_contacts(calculator["contacts"], True) in calculator["prompt"]
    spec = {**assigned, "schema": {}}
    for role in assigned["agents"]:
        assert "check_next" in descriptors(spec, role)


def _project(tmp_path, agents=None, delivery="editor"):
    catalog, node, assigned = _foreground()
    spec = {
        **assigned,
        "run_id": "run-1",
        "owner": "run-1--0",
        "node_id": "foreground",
        "project_id": "check",
        "schema": catalog.schemas[node.output],
        "metadata": {},
        "key": node.output,
        "checkpoint": False,
    }
    if agents is not None:
        spec["agents"] = agents
        spec["delivery"] = {"by": delivery}
        spec["entry"] = delivery
    project = Project(tmp_path, spec["project_id"])
    project.start(spec["key"], spec["owner"], {"type": "foreground@5"})
    return project, spec


def test_exit_requires_current_check_and_recheck_after_edit(tmp_path):
    project, spec = _project(tmp_path)
    turn = tmp_path / "turns" / "t1"
    turn.mkdir(parents=True)
    editor = Control(project, spec, "editor", turn)
    refused = editor.call("deliver")
    assert refused["code"] == "check_next_required" and "workflow.check_next" in refused["error"]
    assert editor.call("send", to="reviewer", message="请复核")["code"] == "check_next_required"
    assert editor.call("pause", reason="缺少资料")["code"] == "check_next_required"
    assert not editor.submission.exists()
    checked = editor.call("check_next")
    revision = project.read(spec["key"])["revision"]
    assert checked == {
        "ok": True,
        "contacts": format_contacts(EDITOR_NOTES, True),
    }
    extra = {"revision", "contacted", "received_from", "reviews", "same_revision_reviews"}
    assert not extra & checked.keys()
    assert editor.checked_revision == revision
    # Editing after the check invalidates it (draft changed through the writer).
    project.edit(
        spec["key"],
        spec["owner"],
        revision,
        [{"op": "add", "path": "/gaps", "value": ["缺资料"]}],
    )
    stale = editor.call("pause", reason="缺少资料")
    assert stale["code"] == "check_next_required" and "已改动" in stale["error"]
    rechecked = editor.call("check_next")
    assert rechecked["ok"] and set(rechecked) == {"ok", "contacts"}
    assert editor.checked_revision == revision + 1
    # With a current check the agent freely chooses pause.
    assert editor.call("pause", reason="缺少资料")["accepted"]


def test_check_then_send_or_deliver_is_free_choice(tmp_path):
    project, spec = _project(tmp_path)
    turn = tmp_path / "turns" / "t1"
    turn.mkdir(parents=True)
    editor = Control(project, spec, "editor", turn)
    editor.call("check_next")
    assert editor.call("send", to="reviewer", message="请独立复核")["accepted"]

    other = tmp_path / "b"
    project2, spec2 = _project(other)
    turn2 = other / "turns" / "t1"
    turn2.mkdir(parents=True)
    e2 = Control(project2, spec2, "editor", turn2)
    e2.call("check_next")
    result = e2.call("deliver")
    # Delivery still applies its own validation; the check itself never blocks a choice.
    assert result.get("code") != "check_next_required"


def test_delegation_and_return_each_need_their_own_check(tmp_path):
    """Exercise Control directly: scripted runtime drivers insert checks themselves."""
    project, spec = _project(tmp_path)
    revision = project.read(spec["key"])["revision"]
    for index, (sender, recipient) in enumerate(
        [
            ("editor", "calculator"),
            ("calculator", "editor"),
            ("editor", "reviewer"),
            ("reviewer", "calculator"),
            ("calculator", "reviewer"),
            ("reviewer", "editor"),
        ]
    ):
        turn = tmp_path / "turns" / str(index)
        turn.mkdir(parents=True)
        actor = Control(project, spec, sender, turn)
        args = {"to": recipient, "message": "核对凭证与用量"}
        assert actor.call("send", **args)["code"] == "check_next_required"
        checked = actor.call("check_next")
        assert checked == {
            "ok": True,
            "contacts": format_contacts(spec["agents"][sender]["contacts"], True),
        }
        assert checked["contacts"] in spec["agents"][sender]["prompt"]
        assert actor.call("send", **args)["accepted"]

    # A reusable read of an unchanged draft does not grant this turn's exit check.
    spec["delivery_revision"] = revision
    final = tmp_path / "turns" / "final"
    final.mkdir()
    editor = Control(project, spec, "editor", final)
    assert editor.call("deliver")["code"] == "check_next_required"
    assert editor.call("check_next")["ok"]
    assert project.read(spec["key"])["revision"] == revision
    result = editor.call("deliver")
    assert not result["accepted"] and result["errors"]  # Incomplete draft.


def test_roles_without_contacts_are_not_gated(tmp_path):
    project, spec = _project(
        tmp_path,
        agents={
            "solo": {
                "task": "solo",
                "contacts": [],
                "tools": [],
                "controls": ["read", "deliver", "pause"],
                "model": "x",
            }
        },
        delivery="solo",
    )
    solo = Control(project, spec, "solo", tmp_path)
    assert "check_next" not in solo.tools
    solo.call("read")
    assert solo.call("deliver").get("code") != "check_next_required"
    assert solo.call("check_next")["code"] == "permission_denied"


def test_minimal_check_response_across_turns(tmp_path):
    project, spec = _project(tmp_path)
    seen = []

    def driver(name, prompt, call):
        if name == "editor" and not seen:
            seen.append(name)
            call("check_next")
            assert call("send", to="reviewer", message="请独立复核")["ok"]
        elif name == "reviewer":
            seen.append(name)
            status = call("check_next")
            assert status == {
                "ok": True,
                "contacts": format_contacts(REVIEWER_NOTES, True),
            }
            assert call("send", to="editor", message="已对照原件")["ok"]
        else:
            seen.append(name)
            status = call("check_next")
            assert status["ok"] and set(status) == {"ok", "contacts"}
            assert status["contacts"] == format_contacts(EDITOR_NOTES, True)
            call("pause", reason="结束测试")

    out = run_node(tmp_path, spec, lambda e: None, lambda: False, driver=driver)
    assert out["status"] == "waiting_input", out
    assert seen == ["editor", "reviewer", "editor"]


def test_task_contacts_are_static_private_and_reversible(tmp_path):
    project, spec = _project(tmp_path)
    note = "首次审阅请委托独立核算。\n收到回复后核对依据和单位。"
    plan = Plan(
        workflow="foreground",
        fields={"product": "测试", "basis": "一件"},
        notes="委托",
        contacts={"reviewer": {"calculator": note}},
    )
    original = resolve(ROOT, project, plan.model_copy(update={"contacts": {}}))
    result = resolve(ROOT, project, plan)
    before = original["nodes"][0]["agents"]
    agents = preview(result)["nodes"][0]["agents"]
    assert result["token"] != original["token"]
    assert "contacts" not in original["plan"]
    assert result["plan"]["contacts"] == plan.contacts
    for name in ("editor", "calculator"):
        assert agents[name] == before[name]
    expected = {**REVIEWER_NOTES, "calculator": note}
    assert agents["reviewer"] == {
        **before["reviewer"],
        "contacts": expected,
        "prompt": before["reviewer"]["prompt"].replace(REVIEWER_NOTES["calculator"], note),
    }
    assert resolve(ROOT, project, Plan(**result["plan"]))["token"] == result["token"]
    spec["agents"] = agents
    plan.contacts["reviewer"]["calculator"] = "预览后另改"
    assert resolve(ROOT, project, plan)["token"] != result["token"]
    for n in range(2):
        turn = tmp_path / f"turn-{n}"
        turn.mkdir()
        reviewer = Control(project, spec, "reviewer", turn)
        assert reviewer.call("check_next") == {
            "ok": True, "contacts": format_contacts(expected, True)
        }
        # No automatic delegation or new exit gate, even with an explicit assignment.
        assert reviewer.call("send", to="editor", message="回复编辑")["accepted"]


def test_task_contacts_preserve_legacy_order_and_defaults():
    cat = Catalog(ROOT)
    node = cat.nodes["model"]
    plan = Plan(workflow="model", contacts={"editor": {"reviewer": "只复核单位"}})
    agent = _assignment(ROOT, node, plan, schema=cat.schemas[node.output])["agents"]["editor"]
    assert list(agent["contacts"].items()) == [("search", ""), ("reviewer", "只复核单位")]
    assert node.agents["editor"].contacts == ["search", "reviewer"]
    plan.contacts["editor"]["reviewer"] = "  "
    default = _assignment(ROOT, node, plan, schema=cat.schemas[node.output])["agents"]["editor"]
    assert default["contacts"] == ["search", "reviewer"]
    assert default["operations"] == agent["operations"]


@pytest.mark.parametrize("who,to", [("new", "editor"), ("editor", "new"), ("editor", "editor")])
def test_task_contacts_cannot_grant_new_routes(who, to):
    cat = Catalog(ROOT)
    with pytest.raises(ValueError, match="协作约定"):
        _assignment(ROOT, cat.nodes["foreground"], Plan(
            workflow="foreground", contacts={who: {to: "不能新增联系人"}}
        ))
