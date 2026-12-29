"""Provider inspection, real MCP dispatch with synthetic database entities only."""

import asyncio
import json
import re
from pathlib import Path
from unittest.mock import Mock, call

import olca_schema as o
import pytest

from backend.lca.pi import business_bindings
from harness.tools.control_openlca import main
from harness.tools.shared.control_openlca import provider, readonly

P = "11111111-2222-3333-4444-555555555555"
F = "aaaaaaab-cccc-dddd-eeee-123456789abc"


@pytest.fixture()
def example(monkeypatch, tmp_path):
    folder = tmp_path / "receipts"
    folder.mkdir()
    monkeypatch.setenv("HARNESS_PROVIDER_DIR", str(folder))
    monkeypatch.setenv("LCA_IPC_LOCK_ROOT", str(tmp_path / "locks"))
    monkeypatch.setenv("OPENLCA_IPC_PORT", "1")
    product = o.Flow(
        id=F,
        name="test product",
        description="Measured as dry matter",
        flow_type=o.FlowType.PRODUCT_FLOW,
        library="source",
        version="01.00.000",
    )
    ref = o.Exchange(
        flow=o.Ref(id=F),
        unit=o.Ref(name="kg"),
        amount=2,
        is_quantitative_reference=True,
        is_input=False,
    )
    physical = o.Exchange(
        flow=o.Ref(name="arbitrary label", id="service"),
        unit=o.Ref(name="kg·km"),
        amount=3,
        is_input=True,
    )
    process = o.Process(
        id=P,
        name="test plant",
        exchanges=[ref, physical],
        description="At the gate",
        location=o.Ref(id="L", name="region"),
        process_documentation=o.ProcessDocumentation(
            valid_from="2020-01-01",
            valid_until="2021-12-31",
            time_description="survey",
        ),
    )
    client = Mock(spec_set=["get"])
    client.get.side_effect = lambda typ, key: {
        (o.Process, P): process,
        (o.Flow, F): product,
    }.get((typ, key))
    monkeypatch.setattr(provider, "create_ipc_client", lambda *_: client)
    return folder, process, product, client


def test_readonly_tool_returns_same_receipt_as_published(example):
    folder, _, _, client = example
    binding = business_bindings(
        Path(__file__).resolve().parents[2], ["control_openlca.inspect_provider"]
    )
    assert binding["control_openlca"]["env"]["WORKFLOW_WRITE_GLOBS"] == "[]"
    descriptors = {t.name: t for t in asyncio.run(main.mcp.list_tools())}
    tool = descriptors["inspect_provider"]
    assert set(tool.input_schema["properties"]) == {
        "flow_id",
        "process_id",
        "timeout_sec",
    }
    assert tool.annotations.read_only_hint
    reply = asyncio.run(
        main.mcp.call_tool("inspect_provider", {"process_id": P, "flow_id": F})
    )
    assert not reply.is_error
    result = reply.structured_content
    assert result["ok"] and result["unit"] == "kg"
    assert result["reference_amount"] == 2 and result["provider_direction"] == "output"
    assert result["process_id"] == P and result["flow_id"] == F
    assert result["flow_description"] == "Measured as dry matter"
    assert not result["flow_description_truncated"]
    assert result["database_identity"]["status"] == "unknown"
    assert result["flow_version"] == "01.00.000"
    assert result["process_description"] == "At the gate"
    assert result["location"]["name"] == "region"
    assert result["period"]["valid_from"] == "2020-01-01"
    assert result["transport_inputs"]["count"] == 1
    assert result["transport_inputs"]["items"][0]["amount"] == 3
    assert result["applied_timeout_sec"] and "lock_wait_ms" in result
    rid = result["provider_receipt_id"]
    assert re.fullmatch(r"provider_[a-f0-9]{24}", rid)
    assert json.loads((folder / (rid + ".json")).read_bytes()) == result
    assert client.get.call_args_list == [call(o.Process, P), call(o.Flow, F)]


@pytest.mark.parametrize(
    "change",
    [
        lambda p, f: setattr(f, "id", "wrong"),
        lambda p, f: setattr(p, "id", "wrong"),
        lambda p, f: setattr(p.exchanges[0].flow, "id", "other"),
        lambda p, f: setattr(p.exchanges[0], "unit", None),
        lambda p, f: setattr(p.exchanges[0], "amount", 0),
        lambda p, f: setattr(p.exchanges[0], "amount", float("inf")),
        lambda p, f: setattr(p.exchanges[0], "amount", -1),
        lambda p, f: setattr(p.exchanges[0], "is_input", True),
        lambda p, f: setattr(p.exchanges[0], "is_avoided_product", True),
        lambda p, f: setattr(p.exchanges[0], "is_quantitative_reference", False),
        lambda p, f: setattr(p.exchanges[1], "is_quantitative_reference", True),
        lambda p, f: setattr(f, "flow_type", o.FlowType.ELEMENTARY_FLOW),
        lambda p, f: setattr(f, "flow_type", o.FlowType.WASTE_FLOW),
        lambda p, f: setattr(f, "flow_type", None),
    ],
)
def test_unverified_or_ineligible_reference_never_issues_receipt(example, change):
    folder, process, flow, _ = example
    change(process, flow)
    result = main.inspect_provider(P, F)
    assert not result["ok"] and "provider_receipt_id" not in result
    assert not list(folder.iterdir())


def test_waste_provider_takes_input_and_missing_fields_remain_unknown(example):
    _, process, flow, _ = example
    flow.flow_type = o.FlowType.WASTE_FLOW
    flow.description = None
    process.process_documentation = None
    process.exchanges[0].is_input = True
    process.exchanges[1].unit = None
    result = main.inspect_provider(P, F)
    assert result["provider_direction"] == "input"
    assert result["flow_description"] is None
    assert result["period"]["valid_from"] is None
    assert result["transport_inputs"]["status"] == "unknown"
    assert result["transport_inputs"]["count"] is None


def test_bounded_exchange_summary_and_standalone_mode(example, monkeypatch):
    folder, process, flow, _ = example
    monkeypatch.delenv("HARNESS_PROVIDER_DIR")
    process.exchanges.extend([process.exchanges[1]] * 13)
    flow.description = "界" * 5000
    result = main.inspect_provider(P, F)
    assert result["ok"] and "provider_receipt_id" not in result
    assert not list(folder.iterdir())
    assert result["flow_description_truncated"]
    inputs = result["transport_inputs"]
    assert inputs["status"] == "detected"
    assert inputs["count"] == 14 and inputs["truncated"]
    assert len(inputs["items"]) == 12
    process.exchanges = process.exchanges[:1]
    assert main.inspect_provider(P, F)["transport_inputs"]["status"] == "none_detected"


def test_receipts_cannot_overwrite_or_follow_redirects(example, monkeypatch):
    folder, *_ = example
    monkeypatch.setattr(provider.secrets, "token_hex", lambda _: "a" * 24)
    result = main.inspect_provider(P, F)
    with pytest.raises(ValueError, match="persist"):
        main.inspect_provider(P, F)
    assert len(list(folder.iterdir())) == 1
    assert json.loads(next(folder.iterdir()).read_bytes()) == result
    monkeypatch.setenv("HARNESS_PROVIDER_DIR", "relative")
    with pytest.raises(ValueError, match="directory"):
        main.inspect_provider(P, F)


def test_connection_success_is_not_database_identity(monkeypatch):
    monkeypatch.setattr(readonly, "probe_ipc", lambda *a, **kw: None)
    result = readonly.health_check("localhost", 1)
    assert result["ok"] and result["database_identity"]["name"] is None
