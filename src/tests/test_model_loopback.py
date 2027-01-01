"""Real Pi runtime, stdio MCPs, provider receipts and baseline over two local fakes."""

import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from backend.lca import pi
from backend.lca.planning import Plan, resolve
from backend.pi_client.process import PiRuntimeClient
from tests.test_mapping_loopback import ROOT, _job, _loopback, _profiles
from tests.test_model_node import COPY, METHOD, ModelDB


def _ipc(db):
    class RPC(BaseHTTPRequestHandler):
        def do_POST(self):
            msg = json.loads(self.rfile.read(int(self.headers["content-length"])))
            method, params = msg["method"], msg.get("params")
            response = {"jsonrpc": "2.0", "id": msg["id"]}
            if method == "data/get" and params["@id"] not in db.entities:
                response["error"] = {"code": 404, "message": "resource not found"}
            else:
                result, err = db.rpc_call(method, params)
                assert not err
                response["result"] = result
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(response).encode())

    return ThreadingHTTPServer(("127.0.0.1", 0), RPC)


@pytest.mark.skipif(not (ROOT / "node_modules/tsx").is_dir(), reason="requires npm ci")
@pytest.mark.parametrize("compact", [True, False, "batch"])
def test_model_loopback(tmp_path, monkeypatch, compact):
    db = ModelDB()
    job = _job(tmp_path, b"meter 10 kWh\nProduct 2 kg\n")

    def select(last):
        rid = re.search(r"provider_[0-9a-f]{24}", str(last))
        return dict(
            id="e",
            receipt=rid[0] if rid else "missing",
            state="matched",
            reason="direct meter",
            basis_quote="@flow_name",
            boundary="clear",
            fulfillment="not_required",
        )

    calls = [
        ("read", {}),
        ("read", {"source": "S1"}),
        (
            "edit",
            dict(
                path="",
                fields={
                    "processes": [
                        dict(
                            id="p",
                            product="Product",
                            reference_quantity=2,
                            unit="kg",
                            ref="meter#L2",
                        )
                    ],
                    "reference_process_id": "p",
                },
            ),
        ),
        (
            "map_record",
            dict(
                id="e",
                process="p",
                flow="power",
                reason="meter",
                observations=[dict(source="S1", line=1, value=10, unit="kWh")],
            ),
        ),
        (
            "mcp__control_openlca__inspect_provider",
            dict(process_id=db.power["provider"], flow_id=db.power["flow_id"]),
        ),
        ("map_select", select),
        (
            "map_summary",
            dict(
                reference_flow=dict(
                    name="Product",
                    observation=dict(source="S1", line=2, value=2, unit="kg"),
                )
            ),
        ),
        ("read", {}),
        ("build_model", {}),
        ("check_next", {}),
        ("deliver", {}),
    ]
    if compact:
        calls = [
            ("read", {}),
            ("read", {"source": "S1"}),
            (
                "edit",
                dict(
                    process=dict(
                        id="p",
                        product="Product",
                        source="S1",
                        line=2,
                        value=2,
                        unit="kg",
                        final=True,
                    )
                ),
            ),
            (
                "map_record",
                dict(
                    id="e",
                    process="p",
                    flow="power",
                    source="S1",
                    line=1,
                    value=10,
                    unit="kWh",
                    reason="meter",
                ),
            ),
            (
                "mcp__control_openlca__inspect_provider",
                dict(process_id=db.power["provider"], flow_id=db.power["flow_id"]),
            ),
            ("map_select", select),
            ("map_summary", {}),
            ("read", {}),
            ("build_model", {}),
            ("check_next", {}),
            ("deliver", {}),
        ]
    if compact == "batch":

        def batch(last):
            choice = select(last)
            del choice["basis_quote"], choice["id"]
            return dict(
                rows=[
                    dict(
                        id="e",
                        process="p",
                        flow="power",
                        source="S1",
                        line=1,
                        value=10,
                        unit="kWh",
                    )
                ],
                choice=choice,
            )

        calls = [
            *calls[:3],
            (
                "mcp__control_openlca__inspect_provider",
                dict(process_id=db.power["provider"]),
            ),
            ("map_record", batch),
            *calls[-4:],
        ]
    names = {
        "read": "schema__read",
        "edit": "schema__edit",
        "map_record": "mapping__record",
        "map_select": "mapping__select",
        "map_summary": "mapping__summary",
        "build_model": "openlca__build_model",
        "deliver": "workflow__deliver",
        "check_next": "workflow__check_next",
        "mcp__control_openlca__inspect_provider": "openlca__inspect_provider",
    }
    calls = [
        (
            "mcp__"
            + ("reader__read" if op == "read" and "source" in args else names[op]),
            args,
        )
        for op, args in calls
    ]
    requests = []
    with _ipc(db) as ipc, _loopback(calls, requests) as model:
        _profiles(tmp_path, model)
        for key, value in dict(
            PI_RUNTIME_MOCK="0",
            PI_MCP_CREATE_ATTEMPTS="1",
            NO_PROXY="127.0.0.1,localhost",
            OPENLCA_IPC_HOST="127.0.0.1",
            OPENLCA_IPC_PORT=str(ipc.server_port),
            LCA_IPC_LOCK_ROOT=str(tmp_path / "locks"),
        ).items():
            monkeypatch.setenv(key, value)
        launch = pi.launch_spec

        def checked_launch(*args):
            # Fail before starting either subprocess if it might use a real port.
            spec = launch(*args)
            for name in ("control_openlca", "harness_control"):
                env = spec.mcp_bindings[name]["env"]
                assert env["OPENLCA_IPC_HOST"] == "127.0.0.1"
                assert env["OPENLCA_IPC_PORT"] == str(ipc.server_port)
            assert set(spec.mcp_bindings["harness_control"]["env"]) == {
                "LCA_TURN_CONTEXT",
                "PYTHONPATH",
                "OPENLCA_IPC_HOST",
                "OPENLCA_IPC_PORT",
            }
            return spec

        monkeypatch.setattr(pi, "launch_spec", checked_launch)
        runtime = PiRuntimeClient(ROOT, private=True)
        monkeypatch.setattr(pi, "shared_runtime", lambda root: runtime)
        plan = Plan(
            workflow="model",
            fields=dict(
                database=COPY,
                target="Product 2 kg",
                boundary="meter",
                process_type="UNIT_PROCESS",
                impact_method_id=METHOD,
            ),
            source_ids=["meter"],
            models={role: "fixture" for role in ("editor", "search", "reviewer")},
        )
        plan.token = resolve(tmp_path, job.p, plan)["token"]
        for server in [ipc, model]:
            threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            state = job.launch(plan, background=False)
        finally:
            runtime.close()
            model.shutdown()
            ipc.shutdown()

    logs = (job.path / state["id"] / "logs.jsonl").read_bytes().splitlines()
    results = [e for e in map(json.loads, logs) if e["type"] == "tool_result"]
    errors = [e for e in results if not e["ok"]]
    assert state["status"] == "committed" and not errors, (state["reason"], errors)
    assert [e["tool"] for e in results] == [op for op, _ in calls]
    assert len(requests) == len(calls) and len(db.writes) == 3 and db.disposed
    doc = job.p.version("model", "v1")
    assert doc["inventory"][0]["quantity"] == 5 and doc["impacts"][0]["quantity"] == 10
    (manifest,) = job.p.history("model")
    assert (
        manifest["build"]["database"] == COPY
        and manifest["build"]["endpoint"] == f"http://127.0.0.1:{ipc.server_port}"
    )
    assert manifest["build"]["status"] == "verified"
    issued = {e["tool"]: e["result"] for e in results}
    offered = {t["function"]["name"]: t["function"] for t in requests[0]["tools"]}
    assert set(offered).issuperset(n for n, _ in calls)
    assert not any("harness_control" in n or "file_reader" in n for n in offered)
    assert "source" not in offered["mcp__schema__read"]["parameters"]["properties"]
    assert "page" not in offered["mcp__reader__read"]["parameters"]["properties"]
    inspection = issued["mcp__openlca__inspect_provider"]
    assert list(manifest["provider_receipts"]) == [inspection["provider_receipt_id"]]
    assert list(manifest["systems"]) == [
        issued["mcp__openlca__build_model"]["system_receipt_id"]
    ]


@pytest.mark.skipif(not (ROOT / "node_modules/tsx").is_dir(), reason="requires npm ci")
@pytest.mark.parametrize("workflow", ["foreground", "impact_analysis"])
def test_grouped_author_delivers_through_pi(tmp_path, monkeypatch, workflow):
    job = _job(tmp_path, b"water 4 kg\nwater factor 3 L/kg\n")
    if workflow == "foreground":
        fields = dict(product="Product", basis="1 kg")
        writes = [
            (
                "mcp__schema__add_flows",
                dict(
                    rows=[
                        dict(
                            id="w",
                            flow="water",
                            process="workshop",
                            kind="water",
                            exchange="external_input",
                            ref="S1#L1",
                            value=4,
                            unit="kg",
                        )
                    ]
                ),
            ),
            (
                "mcp__schema__set_summary",
                dict(
                    coverage="complete",
                    gaps=[],
                    reference_flow=dict(name="Product", quantity=1, unit="kg"),
                ),
            ),
        ]
        actor = "editor"
        formula = dict(expression="a/b", unit="1")
        help_calls = [
            ("mcp__calculation__evaluate", formula),
            ("mcp__workflow__help", dict(tool="calculation", topic="variables")),
            ("mcp__calculation__evaluate", dict(formula, values={"a": 3, "b": 4})),
            ("mcp__workflow__help", dict(tool="schema")),
        ]
    else:
        help_calls = []
        fields = dict(metric="water", baseline="1 kg", scope="contribution")
        writes = [
            (
                "mcp__schema__edit",
                dict(
                    factor_analysis=dict(
                        unit="L",
                        method="direct",
                        items=[
                            dict(
                                id="w",
                                activity=4,
                                unit="kg",
                                activity_ref="S1#L1",
                                factor=3,
                                factor_unit="L/kg",
                                factor_ref="S1#L2",
                            )
                        ],
                        excluded=[],
                    )
                ),
            )
        ]
        actor = "analyst"
    calls = [
        *help_calls,
        ("mcp__schema__read", {}),
        ("mcp__reader__read", {"source": "S1"}),
        *writes,
        ("mcp__workflow__check_next", {}),
        ("mcp__workflow__deliver", {}),
    ]
    requests = []
    with _loopback(
        calls + [("mcp__workflow__pause", dict(reason="fixture failed"))], requests
    ) as model:
        _profiles(tmp_path, model)
        monkeypatch.setenv("PI_RUNTIME_MOCK", "0")
        monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
        runtime = PiRuntimeClient(ROOT, private=True)
        monkeypatch.setattr(pi, "shared_runtime", lambda root: runtime)
        plan = Plan(
            workflow=workflow,
            fields=fields,
            source_ids=["meter"],
            models={actor: "fixture"},
        )
        plan.token = resolve(tmp_path, job.p, plan)["token"]
        threading.Thread(target=model.serve_forever, daemon=True).start()
        try:
            state = job.launch(plan, background=False)
        finally:
            runtime.close()
            model.shutdown()
    assert state["status"] == "committed", (
        state.get("reason"),
        [str(req["messages"][-1]["content"])[:250] for req in requests[-3:]],
    )
    assert len(requests) == len(calls)
    offered = {item["function"]["name"] for item in requests[0]["tools"]}
    assert {name for name, _ in calls} <= offered
    assert not any("mapping" in name or "harness_control" in name for name in offered)
    assert ("mcp__openlca__solve_system" in offered) == (workflow == "impact_analysis")
    assert job.p.version(workflow, "v1")["coverage"] == "complete"
    if workflow == "foreground":
        manual = (ROOT / "harness/tools/calculation/docs/variables.md").read_text(
            "utf8"
        )
        assert manual.splitlines()[0] not in str(requests[0])
        error = requests[1]["messages"][-1]["content"]
        assert 'workflow.help(tool="calculation", topic="variables")' in error
        page, retry, index, draft = [
            json.loads(req["messages"][-1]["content"]) for req in requests[2:6]
        ]
        assert page["text"].strip() == manual.strip()
        assert retry["quantity"] == 0.75
        assert "edit" not in index["topics"] and "batch_edit" not in index["topics"]
        assert "process" not in index["topics"]
        assert "add_flows" in index["topics"] and "set_summary" in index["topics"]
        assert "text" not in index
        assert draft["revision"] == 1
        assert "mcp__schema__edit" not in offered
        assert "mcp__schema__add_flows" in offered
