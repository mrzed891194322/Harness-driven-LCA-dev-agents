"""Check the same journal shape as Pi, including nested MCP outcomes."""

from __future__ import annotations

import csv
import json
import shutil

import pytest

from backend.lca.journal import Journal
from backend.lca.planning import Plan, resolve
from backend.lca.runner import Runner
from scripts import mapping_run_stats as stats

RUN = "2" * 32
PROJECT = "private-study"
SECRET = "secret-study-material"


@pytest.fixture
def journal(tmp_path):
    folder = tmp_path / ".local" / "projects" / PROJECT / "runs" / RUN
    folder.mkdir(parents=True)
    j = Journal(folder, PROJECT, "mapping")
    j.append("run_start", plan={"database": SECRET})
    j.append("turn", agent="editor", turn_id="a")
    return j


def call(
    j,
    id_,
    tool,
    result,
    *,
    turn="a",
    server="harness_control",
    ok=True,
    repeat=False,
    **flags,
):
    meta = dict(
        turn_id=turn,
        call_id=id_,
        provider_call_id="same-id",
        tool=f"mcp__{server}__{tool}",
    )
    for _ in range(2 if repeat else 1):
        j.append("tool_call", **meta, args={"secret": SECRET})
        if result is not None:
            j.append("tool_result", **meta, ok=ok, result=result, **flags)


def test_statistics_match_host_journal_after_real_validation(tmp_path):
    shutil.copytree(stats.ROOT / "harness", tmp_path / "harness")

    def driver(actor, prompt, invoke):
        assert not invoke("read", source="unknown")["ok"]
        assert invoke("read")["ok"]
        assert not invoke("validate")["valid"]
        assert invoke("deliver")["accepted"] is False
        assert invoke("pause", reason="缺少资料")["ok"]

    runner = Runner(tmp_path, PROJECT, driver=driver)
    job = Plan(workflow="mapping", fields={"database": "test"}, notes="无资料")
    job.token = resolve(tmp_path, runner.p, job)["token"]
    state = runner.launch(job, background=False)
    assert state["status"] == "waiting_input", state
    row = stats.summarize(tmp_path, PROJECT, state["id"])
    assert row["运行结局"] == "waiting_input"
    assert row["读取失败数"] == row["预检失败数"] == row["交卷拒收数"] == 1
    assert row["协作回合数"] == 1
    assert row["预检调用故障数"] == row["Agent查库调用数"] == 0


def test_pi_counts_and_private_csv(journal, tmp_path, monkeypatch, capsys):
    j = journal
    call(j, "1", "validate", {"ok": True, "valid": False}, repeat=True)
    call(j, "2", "validate", json.dumps({"ok": True, "valid": True}))
    call(j, "3", "validate", SECRET, ok=False)
    call(j, "4", "map_item", {"ok": True})
    call(j, "5", "map_item", {"ok": False})
    call(j, "6", "edit", SECRET, ok=False)
    call(j, "7", "deliver", {"accepted": False, "ok": False}, ok=False)
    j.append("rejected", tool="deliver", accepted=False, turn_id="a")
    call(j, "8", "evaluate", {"ok": False}, server="calculation")
    call(j, "9", "convert", {"ok": True}, server="calculation")
    j.append("model_end", tool_calls=9, turn_id="a")
    j.append("turn", agent="search", turn_id="b")
    call(j, "1", "read", {"ok": False}, turn="b")
    call(
        j,
        "2",
        "query_descriptors_batch",
        {"ok": False},
        server="control_openlca",
        turn="b",
    )
    call(
        j,
        "3",
        "inspect_provider",
        [
            {
                "ok": True,
                "provider_receipt_id": "provider_" + "f" * 24,
                "payload": SECRET,
            }
        ],
        server="control_openlca",
        turn="b",
    )
    call(j, "4", "map_summary", {"ok": True}, turn="b")
    j.append("turn", agent=SECRET, turn_id="c")
    j.append("turn", agent="editor", turn_id="d")
    for _ in range(310):
        j.append("tool", tool="mcp__harness_control__edit", agent="editor")
    call(j, "1", "deliver", {"accepted": True, "ok": True}, turn="d")
    j.append("delivery", agent="editor")
    j.append("artifact", data={"description": SECRET})
    j.append("run_end", status="committed", reason=SECRET)

    monkeypatch.setattr(stats, "ROOT", tmp_path)
    target = tmp_path / "counts.csv"
    argv = ["--project", PROJECT, "--run-id", RUN, "--csv", str(target)]
    assert stats.main(argv) == 0
    out = capsys.readouterr().out
    row = json.loads(out)
    text = target.read_text("utf-8-sig")
    for forbidden in (PROJECT, SECRET, "provider_", str(tmp_path)):
        assert forbidden not in out + text
    assert list(csv.DictReader(text.splitlines())) == [
        {k: str(v) for k, v in row.items()}
    ]
    assert row["实际参与角色"] == "editor,search,其他"
    assert row["协作回合数"] == 4
    assert row["预检调用数"] == 3
    assert row["预检失败数"] == row["预检调用故障数"] == 1
    assert row["编辑失败数"] == row["读取失败数"] == row["交卷拒收数"] == 1
    assert row["编辑调用数"] == row["交卷失败数"] == 1
    assert row["交卷调用数"] == 2
    assert row["map_summary调用数"] == 1 and row["map_summary失败数"] == 0
    assert row["Agent查库调用数"] == row["计算调用数"] == row["map_item调用数"] == 2
    assert row["inspect_provider次数"] == row["成功供方回执数"] == 1
    assert row["查库失败数"] == row["计算失败数"] == row["map_item失败数"] == 1
    assert stats.main(argv) == 2
    assert target.read_text("utf-8-sig") == text


def test_unknown_results_do_not_turn_into_zero(journal, tmp_path):
    call(journal, "1", "validate", {"ok": True})
    call(journal, "2", "deliver", None)
    call(journal, "3", "inspect_provider", {"ok": True}, server="control_openlca")
    journal.append("run_end", status="needs_attention")
    row = stats.summarize(tmp_path, PROJECT, RUN)
    assert row["缺少返回数"] == 1
    assert row["预检失败数"] == row["交卷拒收数"] == "unknown"
    assert row["成功供方回执数"] == row["交卷失败数"] == "unknown"
    assert row["未授权工具拦截数"] == row["工具明确拒权数"] == "unknown"
    assert row["主稿自动读取数"] == row["自动单位换算数"] == "unknown"
    assert row["预检调用数"] == row["交卷调用数"] == 1


@pytest.mark.parametrize(
    "fault", ["no-end", "gap", "bad-line", "orphan", "pi-mismatch"]
)
def test_partial_or_inconsistent_journal_is_not_zero(journal, fault, tmp_path):
    if fault == "gap":
        journal.seq += 1
    if fault == "orphan":
        journal.append(
            "tool_result",
            turn_id="a",
            call_id="no-start",
            tool="mcp__harness_control__read",
        )
    if fault == "pi-mismatch":
        journal.append("model_end", turn_id="a", tool_calls=4)
    if fault != "no-end":
        journal.append("run_end", status="paused")
    if fault == "bad-line":
        with journal.path.open("a") as log:
            log.write("{")
    row = stats.summarize(tmp_path, PROJECT, RUN)
    assert row["日志结构检查"] == "待核"
    assert row["map_item调用数"] == row["预检失败数"] == "unknown"


def test_rejects_mixed_project_or_wrong_run(journal, tmp_path):
    journal.context["project_id"] = "other"
    journal.append("run_end", status="paused")
    with pytest.raises(ValueError):
        stats.summarize(tmp_path, PROJECT, RUN)
    with pytest.raises(ValueError):
        stats.summarize(tmp_path, "../" + PROJECT, RUN)
    with pytest.raises(ValueError):
        stats.summarize(tmp_path, PROJECT, ".")


def test_rejects_linked_journal(journal, tmp_path):
    target = tmp_path / "other.jsonl"
    journal.path.rename(target)
    journal.path.symlink_to(target)
    with pytest.raises(ValueError):
        stats.summarize(tmp_path, PROJECT, RUN)


def test_mapping_action_and_return_are_counted_once(journal, tmp_path):
    call(journal, "b", "map_candidates", {"ok": True})
    call(
        journal,
        "c",
        "map_select",
        {"ok": False, "code": "permission_denied"},
        ok=False,
        repeat=True,
    )
    call(
        journal,
        "d",
        "map_select",
        json.dumps(
            {"ok": True, "auto_read": True, "auto_conversion": "calc_" + "2" * 24}
        ),
        repeat=True,
    )
    call(journal, "e", "send", {"ok": True, "accepted": True})
    journal.append("budget_hint", turn_id="a", reason="low_budget")
    journal.append("budget_handoff", turn_id="a", reason="max_turns")
    journal.append("run_end", status="needs_attention")
    row = stats.summarize(tmp_path, PROJECT, RUN)
    assert row["回合提醒数"] == row["预算回交数"] == row["主动交接调用数"] == 1
    assert (
        row["自动单位换算数"] == row["工具明确拒权数"] == row["map_select失败数"] == 1
    )
    assert row["map_candidates调用数"] == row["主稿自动读取数"] == 1
    assert row["map_select调用数"] == 2
    assert row["未授权工具拦截数"] == 0


def test_block_and_manual_sharing_count_only_observed_actions(journal, tmp_path):
    call(journal, "a", "edit", "无权限。", ok=False, blocked=True, repeat=True)
    call(journal, "b", "send", {"ok": False, "accepted": False})
    call(journal, "c", "shared_write", {"ok": True, "note_id": SECRET})
    call(journal, "d", "send", {"ok": True, "accepted": True})
    journal.append("turn", agent="search", turn_id="b")
    call(journal, "a", "shared_read", {"ok": True, "text": SECRET}, turn="b")
    journal.append("run_end", status="paused")
    row = stats.summarize(tmp_path, PROJECT, RUN)
    assert row["未授权工具拦截数"] == row["编辑失败数"] == 1
    assert row["工具明确拒权数"] == 0
    assert row["主动交接调用数"] == 2 and row["主动交接失败数"] == 1
    assert row["共享新建调用数"] == row["共享读取调用数"] == 1
    assert row["共享新建失败数"] == row["共享读取失败数"] == 0
    assert not any("转交" in field or "转存" in field for field in row)
    assert SECRET not in str(row)
