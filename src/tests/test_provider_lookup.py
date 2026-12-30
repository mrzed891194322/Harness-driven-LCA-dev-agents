"""Physical MCP calls, including IPC over loopback to a synthetic database."""

import asyncio
import json
import threading

import olca_schema as o
import pytest
from mcp_types import CallToolResult

from harness.tools.control_openlca import main
from tests.test_foreground_builder import MemoryDB
from tests.test_model_loopback import _ipc
from tests.test_provider_evidence import F, P
from tests.test_provider_evidence import example as example


def invoke(name="inspect_provider", **args):
    reply = asyncio.run(main.mcp.call_tool(name, args))
    assert isinstance(reply, CallToolResult)
    assert not reply.is_error
    assert reply.structured_content is not None
    return reply.structured_content


def test_process_only_mcp_and_explicit_pair_over_http(tmp_path, monkeypatch):
    class Database(MemoryDB):
        def rpc_call(self, method, params=None):
            if method == "data/get/descriptor":
                assert params == {"@type": "Process", "@id": self.power["provider"]}
                return o.Ref(id=self.power["provider"], location="ZZ").to_dict(), None
            return super().rpc_call(method, params)

    db = Database()
    pid, fid = db.power["provider"], db.power["flow_id"]
    process = db.entities[pid]
    process.location = o.Ref(id="L", name="Example region")
    process.description = "Includes shipment."
    process.tags = ["distribution"]
    tools = {x.name: x for x in asyncio.run(main.mcp.list_tools())}
    assert tools["inspect_provider"].input_schema["required"] == ["process_id"]
    with _ipc(db) as server:
        for key, value in dict(
            NO_PROXY="127.0.0.1,localhost",
            OPENLCA_IPC_HOST="127.0.0.1",
            OPENLCA_IPC_PORT=str(server.server_port),
            HARNESS_PROVIDER_DIR=str(tmp_path),
            LCA_IPC_LOCK_ROOT=str(tmp_path / "locks"),
        ).items():
            monkeypatch.setenv(key, value)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            compact = invoke(process_id=pid)
            legacy = invoke(process_id=pid, flow_id=fid)
        finally:
            server.shutdown()
            worker.join()
    assert not db.writes
    for result in [compact, legacy]:
        assert result["ok"] and result["unit"] == "kWh"
        assert result["flow_id"] == fid and result["process_id"] == pid
        assert result["process_type"] == o.ProcessType.UNIT_PROCESS.value
        assert result["process_tags"] == ["distribution"]
        assert result["location"] == {"id": "L", "name": "Example region", "code": "ZZ"}
        assert result["provider_direction"] == "output"
        record = json.loads(
            (tmp_path / (result["provider_receipt_id"] + ".json")).read_bytes()
        )
        assert record["process_description"] == process.description
        assert "applied_timeout_sec" in record
        if result is legacy:
            assert record == legacy
        else:
            assert "applied_timeout_sec" not in compact
            assert compact["scope_quotes"] == ["@process_description"]
            assert compact["basis_quotes"] == ["@flow_name", "@process_description"]
            assert compact["excerpts"]["process_description"] == process.description
            assert len(json.dumps(compact)) < len(json.dumps(record))


def test_archive_keeps_details_and_truncated_fields_are_not_shortcuts(example):
    folder, process, flow, _ = example
    process.name = "P" * 1024
    process.description = "X" * 2000
    flow.description = "Y" * 3000
    result = invoke(process_id=P)
    assert result["process_name_truncated"]
    assert result["scope_quotes"] == []
    assert "@flow_description" in result["basis_quotes"]
    assert "@process_description" not in result["basis_quotes"]
    assert result["excerpts"]["process_description"] == "X" * 180 + "…"
    record = json.loads(next(folder.iterdir()).read_bytes())
    assert record["process_description_truncated"]
    assert record["flow_description"] == flow.description
    assert record["transport_inputs"]["items"]


@pytest.mark.parametrize(
    "failure",
    ["wrong_process", "missing", "ambiguous", "no_flow", "mismatch", "elementary"],
)
def test_never_infer_unverified_reference(example, failure):
    folder, process, flow, _ = example
    if failure == "missing":
        process.exchanges[0].is_quantitative_reference = False
    elif failure == "ambiguous":
        process.exchanges[1].is_quantitative_reference = True
    elif failure == "no_flow":
        process.exchanges[0].flow = None
    elif failure == "elementary":
        flow.flow_type = o.FlowType.ELEMENTARY_FLOW
    args = {"flow_id": P} if failure == "mismatch" else {}
    result = invoke(process_id=F if failure == "wrong_process" else P, **args)
    assert not result["ok"] and not list(folder.iterdir())
    assert "provider_receipt_id" not in result
    assert isinstance(result["tips"], str) and 0 < len(result["tips"]) <= 48


@pytest.mark.parametrize("error", [ValueError, RuntimeError, PermissionError])
def test_read_errors_are_short_and_do_not_relay_exception_paths(
    example, monkeypatch, error
):
    def fail(*args):
        raise error("/private/file")

    monkeypatch.setattr(main.system_model, "inspect_system", fail)
    result = invoke("inspect_system", product_system_id=P)
    assert not result["ok"] and "/private" not in str(result)
    if error is PermissionError:
        assert result["code"] == "permission_denied" and "tips" not in result
    else:
        assert isinstance(result["tips"], str) and 0 < len(result["tips"]) <= 48


def test_failed_health_probe_omits_raw_connection_diagnostics(example, monkeypatch):
    record = dict(
        ok=False,
        error="/private/file",
        error_kind="timeout",
        attempts=["/private/file"],
    )
    monkeypatch.setattr(main, "run_health_check", lambda *_: record.copy())
    result = invoke("health_check")
    assert result["error_kind"] == "timeout" and "IPC" in result["tips"]
    assert "/private" not in str(result)
