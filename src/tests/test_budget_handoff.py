"""Role budget recovery across real LangGraph turns with a simulated Pi boundary."""

import pytest

from backend.lca import calculations, mapping_receipts, pi, runtime
from backend.lca.control import Control
from backend.lca.storage import Project, atomic_json


@pytest.fixture
def job(tmp_path):
    def role(*contacts):
        return dict(
            contacts=list(contacts), prompt="核对", model="provider/model", tools=[]
        )

    spec = dict(
        project_id="fixture",
        run_id="trial",
        node_id="target",
        owner="trial--0",
        entry="owner",
        key="report",
        inputs={},
        sources=[],
        checkpoint=False,
        delivery={"by": "owner"},
        metadata={},
        schema={
            "type": "object",
            "required": ["total"],
            "properties": {"total": {"type": "number"}},
        },
        agents={
            "owner": {**role("specialist", "relay"), "write": ["report"]},
            "relay": role("owner", "specialist"),
            "specialist": {**role("owner", "relay"), "write": ["report"]},
        },
    )
    project = Project(tmp_path, spec["project_id"])
    project.start("report", spec["owner"], {"total": 0})
    return project, spec


def simulate(root, spec, monkeypatch, step, stopped=lambda: False):
    events, visits = [], []

    def fake_pi(root, control, prompt, *args):
        visits.append(control.actor)
        return step(control, prompt, len(visits))

    monkeypatch.setattr(runtime, "run_pi", fake_pi)
    result = runtime.run_node(root, spec, events.append, stopped)
    transfers = [e for e in events if e["event"] == "budget_handoff"]
    return result, visits, transfers


def test_recovery_keeps_draft_and_can_still_contact_someone_else(
    tmp_path, job, monkeypatch
):
    project, spec = job

    def role(control, prompt, turn):
        if turn == 1:
            control.call("check_next")
            assert control.call("send", to="specialist", message="请核实")["accepted"]
        elif turn == 2:
            control.call("read")
            assert control.call("edit", fields={"total": 8}, path="")["ok"]
            return pi.BudgetStop("max_turns")
        elif turn == 3:
            assert "max_turns" in prompt
            assert not project.receipt(spec["owner"])
            assert control.call("read")["data"]["total"] == 8
            control.call("check_next")
            assert control.call("send", to="relay", message="请再看")["accepted"]
        elif turn == 4:
            control.call("check_next")
            assert control.call("send", to="owner", message="已复核")["accepted"]
        else:
            control.call("read")
            control.call("check_next")
            assert control.call("deliver")["accepted"]

    out, visits, transfers = simulate(tmp_path, spec, monkeypatch, role)
    assert out["status"] == "accepted"
    assert visits == ["owner", "specialist", "owner", "relay", "owner"]
    assert [(e["agent"], e["to"], e["reason"]) for e in transfers] == [
        ("specialist", "owner", "max_turns")
    ]
    assert project.version("report", "v1")["total"] == 8


def test_fallback_to_sender_bounded_even_if_resent(tmp_path, job, monkeypatch):
    project, spec = job
    spec["entry"] = "relay"
    spec["agents"]["specialist"]["contacts"] = ["relay"]

    def role(control, prompt, turn):
        if control.actor == "relay":
            control.call("check_next")
            control.call("send", to="specialist", message="请核实")
        else:
            return pi.BudgetStop("same_tool_limit")

    out, visits, transfers = simulate(tmp_path, spec, monkeypatch, role)
    assert out["status"] == "needs_attention"
    assert visits == ["relay", "specialist", "relay", "specialist"]
    assert [e["to"] for e in transfers] == ["relay"]
    assert not project.receipt(spec["owner"])


@pytest.mark.parametrize(
    "scenario", ["exhausted", "no_edge", "author", "cancel", "message", "exception"]
)
def test_no_implicit_send_for_ineligible_or_untrusted_stops(
    tmp_path, job, monkeypatch, scenario
):
    project, spec = job
    spec["entry"] = "owner" if scenario == "author" else "specialist"
    if scenario == "no_edge":
        spec["agents"]["specialist"]["contacts"] = ["relay"]
    if scenario == "exhausted":
        spec["budget"] = 1
    paused = False

    def role(control, prompt, turn):
        nonlocal paused
        if scenario == "message":
            return "max_turns"
        if scenario == "exception":
            raise RuntimeError("max_turns")
        if scenario == "cancel":
            paused = True
        return pi.BudgetStop("max_turns")

    out, visits, transfers = simulate(tmp_path, spec, monkeypatch, role, lambda: paused)
    assert out["status"] == ("paused" if paused else "needs_attention")
    assert visits == [spec["entry"]] and not transfers
    assert not project.receipt(spec["owner"])


def test_accepted_action_has_priority_over_stop_signal(tmp_path, job, monkeypatch):
    _, spec = job
    spec["entry"] = "specialist"

    def role(control, prompt, turn):
        control.call("check_next")
        assert control.call("pause", reason="请补交资料")["accepted"]
        return pi.BudgetStop("same_tool_limit")

    out, visits, transfers = simulate(tmp_path, spec, monkeypatch, role)
    assert out["status"] == "waiting_input"
    assert visits == ["specialist"] and not transfers


def test_forced_return_cannot_reuse_delivery_read(tmp_path, job, monkeypatch):
    _, spec = job

    def role(control, prompt, turn):
        if turn == 1:
            assert control.call("read")["ok"]
            control.call("check_next")
            assert control.call("send", to="specialist", message="请复核")["ok"]
        elif turn == 2:
            return pi.BudgetStop("max_turns")
        else:
            assert not control.call("deliver")["ok"]
            assert control.call("read")["ok"]
            control.call("check_next")
            assert control.call("deliver")["accepted"]

    out, visits, _ = simulate(tmp_path, spec, monkeypatch, role)
    assert visits == ["owner", "specialist", "owner"]
    assert out["status"] == "accepted"


def test_only_verified_ids_from_current_run_and_authorized_tools(tmp_path, job):
    project, spec = job
    control = Control(project, spec, "specialist", tmp_path)
    tools = spec["agents"]["specialist"]["tools"]
    calc, provider = "calc_" + "4" * 24, "provider_" + "e" * 24
    calc_result = {"ok": True, "calculation_id": calc}
    offer_result = {"ok": True, "reference_amount": 1, "provider_receipt_id": provider}
    action = "mcp__calculation__evaluate"
    lookup = "mcp__control_openlca__inspect_provider"
    atomic_json(
        calculations.directory(project, "other") / (calc + ".json"), calc_result
    )
    atomic_json(
        mapping_receipts.directory(project, "trial") / (provider + ".json"),
        offer_result,
    )
    assert pi._verified_receipt(control, lookup, offer_result) is None
    tools.extend(
        ["calculation.evaluate", "control_openlca.inspect_provider", "external.lookup"]
    )
    assert pi._verified_receipt(control, action, calc_result) is None
    atomic_json(
        calculations.directory(project, "trial") / (calc + ".json"), calc_result
    )
    assert pi._verified_receipt(control, lookup, offer_result) == provider
    assert pi._verified_receipt(control, action, calc_result) == calc
    assert pi._verified_receipt(control, "mcp__external__lookup", offer_result) is None
    for payload in (
        str(offer_result),
        {"text": provider, "ok": True},
        {**offer_result, "ok": False},
    ):
        assert pi._verified_receipt(control, lookup, payload) is None
    stop = pi.BudgetStop("max_turns", (calc, provider))
    assert provider not in runtime._return_note(spec, "specialist", "owner", stop)
    spec["schema"] = {"properties": {"type": {"const": "mapping@3"}}}
    note = runtime._return_note(spec, "specialist", "owner", stop)
    assert calc in note and provider in note


def test_system_receipts_require_the_target_system_reader(job):
    _, spec = job
    rid, calc = "system_" + "a" * 24, "calc_" + "1" * 24
    stop = pi.BudgetStop("max_turns", (rid, calc))
    reader = "control_openlca.read_system_result"
    spec["agents"]["specialist"]["tools"] = [reader]
    owner = spec["agents"]["owner"]
    owner["controls"] = ["read", "read_receipt"]
    owner["tools"] = ["control_openlca.solve_system"]
    note = runtime._return_note(spec, "specialist", "owner", stop)
    assert calc in note and rid not in note and reader not in note
    owner["controls"] = ["read"]
    owner["tools"] = [reader]
    note = runtime._return_note(spec, "specialist", "owner", stop)
    assert rid in note and reader in note and "system_receipt_id" in note
    assert calc not in note and "可用 read 核实" not in note


def test_only_explicit_guard_exhaustion_can_recover():
    limit = dict(submitted=False, abort_reason="max_turns")
    assert pi._exhausted(dict(status="ok", settle=limit))
    assert pi._exhausted(
        dict(status="ok", settle={**limit, "abort_reason": "same_tool_limit"})
    )
    for response in [
        dict(status="ok", message="max_turns"),
        dict(status="error", settle=limit),
        dict(status="ok", settle={**limit, "submitted": True}),
        dict(status="ok", settle=limit, outcome={"stop_reason": "error"}),
        dict(status="ok", settle=limit, outcome={"connection_signal": "native"}),
        dict(status="ok", settle=limit, outcome={"model_connection_failure": True}),
        *[
            dict(status="ok", settle={**limit, "abort_reason": reason})
            for reason in ["timeout", "model_error", "too_many_rejections", ""]
        ],
    ]:
        assert not pi._exhausted(response)


def test_unlisted_mcp_calls_and_budget_recovery_in_pi(tmp_path, job, monkeypatch):
    """SDK bypasses tool_call on missing tools. Check the model's next request and the original audit."""
    import shutil
    import threading
    from pathlib import Path

    from backend.pi_client.process import PiRuntimeClient
    from tests.test_mapping_loopback import _loopback

    root = Path(__file__).resolve().parents[2]
    if not (root / "node_modules/tsx").is_dir():
        pytest.skip("requires npm ci")
    _, spec = job
    spec["workspace"] = True
    spec["agents"]["specialist"]["write"] = []
    for cfg in spec["agents"].values():
        cfg["model"] = "fixture"
    work = Project(tmp_path, spec["project_id"], workspace=True)
    atomic_json(
        work.path / ".run.json",
        dict(run_id=spec["run_id"], output=spec["key"], version="v1", revision=0),
    )
    work.start(spec["key"], spec["owner"], {"total": 12})
    shutil.copytree(root / "harness", tmp_path / "harness")
    (tmp_path / "src").symlink_to(root / "src", target_is_directory=True)
    for name in ("config.toml", "pyproject.toml"):
        (tmp_path / name).touch()

    launch = pi.launch_spec

    def short_segment(*args):
        session = launch(*args)
        session.turn_context["settle"]["max_turns"] = 5
        return session

    monkeypatch.setattr(pi, "launch_spec", short_segment)
    monkeypatch.setenv("PI_RUNTIME_MOCK", "0")
    monkeypatch.setenv("PI_MCP_CREATE_ATTEMPTS", "1")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    client = PiRuntimeClient(root, private=True)
    monkeypatch.setattr(pi, "shared_runtime", lambda root: client)
    calls = [
        ("check_next", {}),
        ("send", dict(to="specialist", message="请核对")),
        ("edit", dict(path="", fields={"total": 999})),
        ("deliver", {}),
        ("unknown_operation", {}),
        ("read", {}),
        ("validate", {}),
        ("read", {}),
        ("check_next", {}),
        ("deliver", {}),
    ]
    requests, events = [], []
    with _loopback(calls, requests) as server:
        url = f"http://127.0.0.1:{server.server_port}/v1"
        atomic_json(
            tmp_path / ".local/credentials/pi-models.json",
            {
                "providers": {
                    "loopback": dict(
                        baseUrl=url,
                        api="openai-completions",
                        apiKey="local",
                        models=[{"id": "fixture"}],
                    )
                }
            },
        )
        atomic_json(
            tmp_path / ".local/model_profiles.json",
            {
                "fixture": dict(
                    provider="loopback",
                    api_type="openai-completions",
                    base_url=url,
                    model_id="fixture",
                )
            },
        )
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            result = runtime.run_node(tmp_path, spec, events.append, lambda: False)
        finally:
            client.close()
            server.shutdown()
    assert result["status"] == "accepted", result
    assert work.version("report", "v1")["total"] == 12
    assert len(requests) == len(calls)
    for index in (3, 4):
        text = requests[index]["messages"][-1]["content"]
        assert text == "当前角色无权限。"
    assert requests[5]["messages"][-2]["content"] == "当前角色无权限。"
    assert "连续" in str(requests[5]["messages"][-1])
    assert "1 次" in str(requests[6]["messages"][-1])
    assert "max_turns" in str(requests[7]["messages"][-1])
    assert any(
        "not found" in str(e["result"]) for e in events if e["event"] == "tool_result"
    )
    assert [e["to"] for e in events if e["event"] == "budget_handoff"] == ["owner"]
