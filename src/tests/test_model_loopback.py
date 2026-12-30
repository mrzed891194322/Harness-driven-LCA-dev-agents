"""Real Pi runtime, stdio MCPs, provider receipts and baseline over two local fakes."""

import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from backend.lca import pi
from backend.lca.planning import Plan, resolve
from backend.pi_client.process import PiRuntimeClient
from tests.test_mapping_loopback import CONTROL, ROOT, _job, _loopback, _profiles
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
@pytest.mark.parametrize("compact", [True, False])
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
        ("deliver", {}),
    ]
    if compact:
        calls = [
            ("read", {"source": "model"}),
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
            ("deliver", {}),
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
            HARNESS_MODEL_COPY=COPY,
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
            assert (
                spec.mcp_bindings["harness_control"]["env"]["HARNESS_MODEL_COPY"]
                == COPY
            )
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
    assert [e["tool"] for e in results] == [
        op if op.startswith("mcp__") else CONTROL + op for op, _ in calls
    ]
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
    inspection = issued["mcp__control_openlca__inspect_provider"]
    assert list(manifest["provider_receipts"]) == [inspection["provider_receipt_id"]]
    assert list(manifest["systems"]) == [
        issued[CONTROL + "build_model"]["system_receipt_id"]
    ]
