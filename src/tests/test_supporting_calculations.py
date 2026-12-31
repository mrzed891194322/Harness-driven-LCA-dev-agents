"""Seal only cited arithmetic from this run, separately from adopted results."""

import json
from io import BytesIO
from zipfile import ZipFile

import pytest

from backend.lca import calculations, receipt_references
from backend.lca.storage import atomic_json, load_json
from tests.test_lca_workflow import (
    URL,
    cited_doc,
    client,
    doc,
    execute,
    plan,
    revise,
    upload,
)
from tests.test_mapping_actions import compute, direct, ok
from tests.test_output_contracts import make_control

pytest_plugins = ["tests.test_lca_workflow", "tests.test_mapping_actions"]


def _scale(key, factor=3):
    return compute(
        expression=f"a*{factor}",
        unit="kg",
        inputs=[dict(name="a", calculation_id=key)],
    )


def test_archive_covers_supporting_draft_and_reviewer_work_across_rebuild(
    root, monkeypatch
):
    work = root / "workspace/projects/case"
    used = {}

    def driver(actor, prompt, call):
        call("read")
        run = load_json(work / ".run.json")["run_id"]
        folder = work / "runs" / run / "calculations"
        folder.mkdir(parents=True, exist_ok=True)
        monkeypatch.setenv("LCA_CALC_DIR", str(folder))
        if not used:
            used["first"] = compute(expression="1/3", unit="kg", places=2)
            used["second"] = _scale(used["first"])
            used["third"] = _scale(used["second"], 7)
            used["extra"] = compute(expression="12", unit="L")
            discard = compute(expression="333", unit="kWh")
            draft = cited_doc(sid)
            revise(call, draft)
            assert call(
                "set_summary",
                reference_flow=draft["reference_flow"],
                coverage="partial",
                gaps=[f"查验（{used['extra']}）。另见{used['third']}。"],
            )["ok"]
            assert discard not in call("read")["data"].get("gaps", [])
            assert call("send", to="reviewer", message="核对样本依据")["ok"]
        elif actor == "reviewer":
            used["review"] = compute(expression="7*12", unit="L")
            assert call("review", verdict="checked", note="核过" + used["review"])["ok"]
            assert call("send", to="editor", message="核对完成")["ok"]
        else:
            answer = call("deliver")
            assert (
                answer["accepted"]
                and "supporting_calculations" not in answer["receipt"]
            )

    api = client(root, driver)
    sid = upload(api, b"20 kg")
    assert execute(api, plan(sid))["status"] == "committed"

    def repeat(actor, prompt, call):
        call("read")
        draft = cited_doc(sid)
        revise(call, draft)
        assert call(
            "set_summary",
            reference_flow=draft["reference_flow"],
            coverage="partial",
            gaps=["历史材料举例 " + used["third"]],
        )["ok"]
        assert call("deliver")["accepted"]

    assert execute(client(root, repeat), plan(sid))["version"] == "v2"

    def manifest(version):
        path = f"{URL}/history/foreground/{version}/archive"
        with ZipFile(BytesIO(api.get(path).content)) as z:
            return json.loads(z.read("manifest.json"))

    first = manifest("v1")
    assert "calculations" not in first and "unresolved_calculations" not in first
    support = first["supporting_calculations"]
    assert set(support) == set(used.values())
    assert support[used["first"]]["exact"] == "1/3"
    assert support[used["second"]]["quantity"] == 1
    assert support[used["review"]]["quantity"] == 84
    second = manifest("v2")
    assert second["unresolved_calculations"] == {used["third"]: "unavailable"}
    assert "supporting_calculations" not in second


def test_quoted_readings_and_incomplete_identifiers_are_not_citations():
    key = "calc_" + "f" * 24
    sample = dict(
        raw={"value": key},
        basis_quote=key,
        scope_quote=key,
        quote=key,
        names=[key + "1", key + "_x", "a" + key, key[:-1]],
    )
    assert list(receipt_references.citations(sample)) == []


@pytest.mark.parametrize(
    "issue", ["missing", "precision", "quantity", "unit", "cycle", "path"]
)
def test_bad_chain_not_used_or_exported(tmp_path, monkeypatch, issue):
    ctl = make_control(tmp_path)
    folder = calculations.directory(ctl.project, "r")
    folder.mkdir(parents=True)
    monkeypatch.setenv("LCA_CALC_DIR", str(folder))
    first = compute(expression="1/4", unit="kg")
    last = _scale(first)
    path = folder / (first + ".json")
    if issue == "missing":
        path.unlink()
    elif issue == "precision":
        atomic_json(path, {**load_json(path), "quantity": 0.3})
    else:
        path = folder / (last + ".json")
        data = load_json(path)
        data["inputs"][0].update(
            {
                "quantity": dict(quantity=0.3),
                "unit": dict(unit="L"),
                "cycle": dict(calculation_id=last, quantity=data["quantity"]),
                "path": dict(calculation_id="../foreign"),
            }[issue]
        )
        atomic_json(path, data)
    ok(ctl, "read")
    row = dict(tag="A", evidence=["旁证 " + last])
    ok(ctl, "edit", changes=[dict(op="add", path="/scores/-", value=row)])
    ok(ctl, "deliver")
    receipt = ctl.project.history("example")[0]
    assert "supporting_calculations" not in receipt and "calculations" not in receipt
    assert receipt["unresolved_calculations"][last] == "invalid_dependency"
    assert "../foreign" not in receipt["unresolved_calculations"]


def test_adopted_and_supporting_calculations_are_disjoint(tmp_path, monkeypatch):
    ctl = make_control(tmp_path)
    folder = calculations.directory(ctl.project, "r")
    folder.mkdir(parents=True)
    monkeypatch.setenv("LCA_CALC_DIR", str(folder))
    first = compute(expression="1/4", unit="kg")
    second = _scale(first)
    third = _scale(second)
    row = dict(
        tag="A",
        calculation_id=first,
        quantity=0.25,
        unit="kg",
        conclusions=[first, second, third, third],
    )
    ok(ctl, "read")
    ok(ctl, "edit", changes=[dict(op="add", path="/scores/-", value=row)])
    ok(ctl, "deliver")
    saved = ctl.project.receipt(ctl.spec["owner"])
    assert set(saved["calculations"]) == {first}
    assert set(saved["supporting_calculations"]) == {second, third}


def test_mapping_decision_reference_still_requires_verifiable_links(editor):
    ok(editor, "read")
    ok(editor, "map_item", **direct())
    first = compute(expression="1/4", unit="kg")
    second = _scale(first)
    path = calculations.directory(editor.project, "trial") / (second + ".json")
    record = load_json(path)
    record["inputs"][0]["unit"] = "L"
    atomic_json(path, record)
    result = editor.call(
        "map_summary", database_status="available", gaps=["假设 " + second]
    )
    assert not result["ok"] and second in result["error"]


def test_review_history_and_exception_archived_without_elevating_role(
    tmp_path, monkeypatch
):
    ctl = make_control(tmp_path)
    ctl.spec["agents"]["left"]["controls"].remove("read_receipt")
    folder = calculations.directory(ctl.project, "r")
    folder.mkdir(parents=True)
    monkeypatch.setenv("LCA_CALC_DIR", str(folder))
    review = compute(expression="39*2", unit="kg")
    explanation = compute(expression="39*3", unit="kg")
    assert ctl.call("read", calculation_id=review)["code"] == "permission_denied"
    ok(ctl, "read")
    ok(ctl, "edit", changes=[dict(op="add", path="/scores/-", value={"tag": "a"})])
    ok(ctl, "review", verdict="uncertain", note="另算 " + review)
    ok(ctl, "edit", changes=[dict(op="add", path="/scores/0/note", value="三批")])
    assert not ctl.call("deliver")["accepted"] and not ctl.project.history("example")
    answer = ok(ctl, "deliver", unreviewed_reason="已改用本次复算 " + explanation)
    assert "39*2" not in json.dumps(answer)
    saved = ctl.project.history("example")[0]
    assert not saved["reviews"][0]["same_revision"]
    assert set(saved["supporting_calculations"]) == {review, explanation}


def test_no_links_to_other_run_even_when_receipt_id_matches(tmp_path, monkeypatch):
    ctl = make_control(tmp_path)
    other = calculations.directory(ctl.project, "other")
    other.mkdir(parents=True)
    monkeypatch.setenv("LCA_CALC_DIR", str(other))
    key = compute(expression="66*6", unit="kg")
    folder = calculations.directory(ctl.project, "r")
    folder.mkdir(parents=True)
    path = folder / (key + ".json")
    path.symlink_to(other / path.name)
    ok(ctl, "read")
    row = dict(tag="A", evidence=[key])
    ok(ctl, "edit", changes=[dict(op="add", path="/scores/-", value=row)])
    ok(ctl, "deliver")
    saved = ctl.project.history("example")[0]
    assert saved["unresolved_calculations"] == {key: "unavailable"}
    assert "supporting_calculations" not in saved
