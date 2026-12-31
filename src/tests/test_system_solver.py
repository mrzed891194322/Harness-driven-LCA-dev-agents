"""Exercise the real MCP and olca-ipc adapters against an in-memory JSON-RPC server."""

import asyncio
from uuid import UUID

import olca_ipc
import olca_schema as o
import pytest

from harness.tools.control_openlca import main
from harness.tools.shared.control_openlca import (
    system_model,
    system_receipts,
    system_solver,
)
from harness.tools.shared.control_openlca.category import locked_category

SYS, ROOT, UPSTREAM, PRODUCT, RESOURCE, CO2, METHOD, IMPACT, GLOBAL, LOC = [
    str(UUID(int=i)) for i in range(1, 11)
]
P = dict(name="demand", context_id=ROOT, baseline=2, low=1.8, high=2.2)


class Fake(olca_ipc.Client):
    def __init__(self):
        # No HTTP session, even when a test fails.
        self.calls = []
        self.setups = []
        self.disposed = []
        self.failure = None
        self.creates = 0
        self.root = o.Ref(id=ROOT, name="Assembly", ref_type=o.RefType.Process)
        self.upstream = o.Ref(id=UPSTREAM, name="Supplier", ref_type=o.RefType.Process)
        self.feed = o.Ref(id=RESOURCE, flow_type=o.FlowType.PRODUCT_FLOW)
        self.product = o.Ref(id=PRODUCT, flow_type=o.FlowType.PRODUCT_FLOW)
        self.parameter = o.Parameter(
            id=GLOBAL, name="demand", is_input_parameter=True, value=2
        )
        self.impact = o.Ref(id=IMPACT, name="Climate", ref_unit="kg CO2 eq")
        self.system = o.ProductSystem(
            id=SYS,
            name="Fixture",
            ref_process=self.root,
            ref_exchange=o.ExchangeRef(internal_id=1),
            target_amount=1,
            processes=[self.root, self.upstream],
            process_links=[
                o.ProcessLink(
                    process=self.root,
                    provider=self.upstream,
                    flow=self.feed,
                    exchange=o.ExchangeRef(internal_id=2),
                )
            ],
        )
        self.process = o.Process(
            id=ROOT,
            name="Assembly",
            exchanges=[
                o.Exchange(
                    internal_id=1,
                    flow=self.product,
                    unit=o.Ref(id="unit", name="kg"),
                    flow_property=o.Ref(id="property"),
                    is_input=False,
                    is_quantitative_reference=True,
                    amount=1,
                ),
                o.Exchange(
                    internal_id=2,
                    flow=self.feed,
                    is_input=True,
                    amount=2,
                    amount_formula="demand",
                ),
            ],
        )
        self.method = o.ImpactMethod(id=METHOD, impact_categories=[self.impact])
        supplier = o.Process(
            id=UPSTREAM,
            name="Supplier",
            exchanges=[
                o.Exchange(
                    internal_id=1,
                    flow=self.feed,
                    is_input=False,
                    is_quantitative_reference=True,
                    amount=1,
                )
            ],
        )
        self.entities = {
            e.id: e
            for e in [self.system, self.process, supplier, self.method, self.parameter]
        }

    def get(self, model_type, uid=None, name=None):
        return super().get(model_type, uid) if uid in self.entities else None

    def rpc_call(self, method, params=None):
        self.calls.append(method)
        if method == "data/get":
            e = self.entities[params["@id"]]
            assert type(e).__name__ == params["@type"]
            return e.to_dict(), None
        if method == "data/get/parameters":
            assert params == {"@type": "Process", "@id": ROOT}
            return [self.parameter.to_dict()], None
        if method == "data/get/descriptors":
            assert params == {"@type": "Parameter"}
            return [self.parameter.to_ref().to_dict()], None
        if method == "data/get/providers":
            assert params["@id"] == RESOURCE
            return [o.TechFlow(flow=self.feed, provider=self.upstream).to_dict()], None
        if method == "data/put":
            self.creates += 1
            assert params["refProcess"]["@id"] == ROOT
            assert params["category"] == locked_category()
            obj = o.ProductSystem.from_dict(params)
            assert obj.id not in self.entities
            self.entities[obj.id] = obj
            if self.failure == "create":
                raise RuntimeError("Unknown outcome")
            return obj.to_ref().to_dict(), None
        if method == "result/calculate":
            self.setups.append(params)
            return {"@id": str(len(self.setups))}, None
        if method == "result/state":
            return {
                "@id": params["@id"],
                "isReady": True,
                "error": "failed" if self.failure == "state" else None,
            }, None
        if method == "result/dispose":
            self.disposed.append(params["@id"])
            if self.failure == "dispose":
                raise RuntimeError("failed")
            return {}, None
        setup = self.setups[-1]
        demand = next(
            (v["value"] for v in setup.get("parameters", []) if v["name"] == "demand"),
            2,
        )
        amount = setup["amount"]
        inventory = amount * (2 + 4 * demand)
        if method == "result/total-flows":
            f = o.Ref(id=CO2, name="Carbon dioxide", category="Air", ref_unit="kg")
            values = [
                o.EnviFlowValue(
                    envi_flow=o.EnviFlow(flow=f, is_input=False),
                    amount=None if self.failure == "empty" else inventory,
                ).to_dict()
            ]
            if self.failure == "ambiguous":
                values.append(
                    o.EnviFlowValue(
                        envi_flow=o.EnviFlow(
                            flow=f, is_input=True, location=o.Ref(id=LOC)
                        ),
                        amount=3,
                    ).to_dict()
                )
            return values, None
        if method == "result/total-impacts":
            return [
                o.ImpactValue(
                    impact_category=self.impact, amount=2 * inventory
                ).to_dict()
            ], None
        if method in ("result/flow-contributions-of", "result/impact-contributions-of"):
            scale = amount * (2 if "impactCategory" in params else 1)
            entries = [
                (self.root, self.product, 2),
                (self.upstream, self.feed, 4 * demand),
            ]
            if self.failure == "unbalanced":
                entries.pop()
            return [
                o.TechFlowValue(
                    tech_flow=o.TechFlow(provider=provider, flow=flow), amount=scale * q
                ).to_dict()
                for provider, flow, q in entries
            ], None
        raise AssertionError(method)


@pytest.fixture
def ipc(tmp_path, monkeypatch):
    fake = Fake()
    for module in (system_model, system_solver):
        monkeypatch.setattr(module, "create_ipc_client", lambda *a: fake)
    monkeypatch.setenv("HARNESS_SYSTEM_DIR", str(tmp_path))
    monkeypatch.setenv("LCA_IPC_LOCK_ROOT", str(tmp_path / "locks"))
    monkeypatch.delenv("HARNESS_CREATE_SYSTEM_PROCESS", raising=False)
    return fake


def call(name, **args):
    result = asyncio.run(main.mcp.call_tool(name, args))
    assert not result.is_error, result.content
    return result.structured_content


def test_inspection_and_inventory_are_readonly(ipc, tmp_path):
    info = call("inspect_system", product_system_id=SYS, impact_method_id=METHOD)
    assert info["parameters"][0]["context_id"] == ROOT
    assert info["impact_categories"][0]["impact_id"] == IMPACT
    assert info["unit"] == "kg" and info["graph"]["status"] == "success"
    doc = call("solve_system", product_system_id=SYS, amount=3)
    key = doc["system_receipt_id"]
    assert system_receipts.read_record(tmp_path, key)["inventory"][0]["quantity"] == 30
    assert doc["inventory"][0]["compartment"] == "Air"
    assert doc["impacts"] == [] and not doc["truncated"]
    assert ipc.disposed == ["1"] and "result/total-impacts" not in ipc.calls
    assert ipc.setups[0]["unit"]["@id"] == "unit"
    assert ipc.setups[0]["flowProperty"]["@id"] == "property"
    assert ipc.creates == 0


def test_scoped_recalculation_direct_contributions_and_paging(ipc, tmp_path):
    doc = call(
        "solve_system",
        product_system_id=SYS,
        amount=1,
        impact_method_id=METHOD,
        flow_ids=[dict(flow_id=CO2, direction="output", location_id=None)],
        impact_ids=[IMPACT],
        parameter=P,
    )
    key = doc["system_receipt_id"]
    assert ipc.disposed == ["1", "2", "3"]
    assert [s["parameters"][0]["value"] for s in ipc.setups] == [2, 1.8, 2.2]
    assert all(s["parameters"][0]["context"]["@id"] == ROOT for s in ipc.setups)
    assert doc["counts"]["contributions"] == 4 and doc["truncated"]
    assert doc["impacts"][0]["quantity"] == 20
    assert doc["scenarios"][0]["low"] == pytest.approx(9.2)
    assert doc["scenarios"][0]["high"] == pytest.approx(10.8)
    assert doc["scenarios"][1]["direction"] is None
    assert doc["scenarios"][1]["high"] == pytest.approx(21.6)
    assert doc["contribution_checks"][0]["residual"] == 0
    assert doc["contributions"][0]["quantity"] == 8
    assert len(system_receipts.read_record(tmp_path, key)["contributions"]) == 4
    page = call(
        "read_system_result",
        system_receipt_id=key,
        section="contributions",
        search=IMPACT,
        limit=1,
    )
    assert page["next_offset"] == 1 and page["items"][0]["quantity"] == 16
    assert page["items"][0]["flow_id"] == RESOURCE
    assert page["indices"] == [2]


def test_global_parameter_has_no_process_context(ipc):
    param = {**P, "context_id": None}
    doc = call(
        "solve_system", product_system_id=SYS, amount=1, flow_ids=[CO2], parameter=param
    )
    assert doc["parameter"]["context_id"] is None
    assert all("context" not in s["parameters"][0] for s in ipc.setups)


@pytest.mark.parametrize(
    "failure", ["dispose", "state", "unbalanced", "empty", "ambiguous"]
)
def test_invalid_results_never_become_evidence(ipc, tmp_path, failure):
    ipc.failure = failure
    with pytest.raises((ValueError, RuntimeError)):
        main.solve_system(SYS, 1, flow_ids=[CO2])
    assert ipc.disposed == ["1"]
    assert not list(tmp_path.glob("system_*.json"))


def test_direction_and_location_disambiguate_same_flow(ipc):
    ipc.failure = "ambiguous"
    doc = call(
        "solve_system",
        product_system_id=SYS,
        amount=1,
        flow_ids=[dict(flow_id=CO2, direction="output", location_id=None)],
    )
    assert doc["inventory"][1]["location_id"] == LOC
    assert doc["contribution_checks"][0]["quantity"] == 10


@pytest.mark.parametrize(
    "change",
    [
        dict(high=1),
        dict(low=2),
        dict(baseline=2.1),
        dict(context_id=SYS),
        dict(name="other"),
    ],
)
def test_invalid_parameters_rejected_before_calculation(ipc, change):
    with pytest.raises(ValueError):
        main.solve_system(SYS, 1, flow_ids=[CO2], parameter={**P, **change})
    assert not ipc.setups


def test_graph_or_method_mismatch_rejected(ipc):
    with pytest.raises(ValueError):
        main.solve_system(SYS, 1, impact_method_id=METHOD, impact_ids=[PRODUCT])
    ipc.system.process_links = []
    with pytest.raises(ValueError, match="graph"):
        main.solve_system(SYS, 1)
    assert not ipc.setups


def test_create_only_when_authorized_and_only_once(ipc, monkeypatch):
    with pytest.raises(PermissionError):
        main.create_system(ROOT)
    monkeypatch.setenv("HARNESS_CREATE_SYSTEM_PROCESS", ROOT)
    with pytest.raises(PermissionError):
        main.create_system(UPSTREAM)
    assert ipc.creates == 0
    result = call("create_system", reference_process_id=ROOT)
    assert result["operation"] == "create_system" and result["product_system_id"] != SYS
    assert ipc.entities[result["product_system_id"]].category == locked_category()
    with pytest.raises(ValueError):
        main.create_system(ROOT)
    assert (
        ipc.creates == 1
        and "data/create/system" not in ipc.calls
        and "data/delete" not in ipc.calls
    )


def test_uncertain_creation_blocks_retry(ipc, monkeypatch):
    monkeypatch.setenv("HARNESS_CREATE_SYSTEM_PROCESS", ROOT)
    ipc.failure = "create"
    with pytest.raises(RuntimeError):
        main.create_system(ROOT)
    with pytest.raises(ValueError):
        main.create_system(ROOT)
    assert ipc.creates == 1


def test_receipt_scope_and_symlinks(ipc, tmp_path, monkeypatch):
    doc = main.solve_system(SYS, 1)
    key = doc["system_receipt_id"]
    other = tmp_path / "other"
    other.mkdir()
    monkeypatch.setenv("HARNESS_SYSTEM_DIR", str(other))
    with pytest.raises(ValueError):
        main.read_system_result(key, "inventory")
    with pytest.raises(ValueError):
        main.read_system_result("../" + key, "inventory")
    (other / (key + ".json")).symlink_to(tmp_path / (key + ".json"))
    with pytest.raises(ValueError):
        main.read_system_result(key, "inventory")


def test_off_graph_cycle_does_not_count_as_linked(ipc):
    a, b = o.Ref(id="orphan-a"), o.Ref(id="orphan-b")
    ipc.system.processes.extend([a, b])
    ipc.system.process_links.extend(
        [
            o.ProcessLink(process=a, provider=b, flow=ipc.feed),
            o.ProcessLink(process=b, provider=a, flow=ipc.feed),
        ]
    )
    info = main.inspect_system(SYS)
    assert info["graph"]["unreachable_count"] == 2
    with pytest.raises(ValueError, match="graph"):
        main.solve_system(SYS, 1)


def test_preserve_other_baseline_overrides_and_reject_protected_change(ipc):
    chosen = o.ParameterRedef(
        name="demand", context=ipc.root, value=2, is_protected=True
    )
    other = o.ParameterRedef(name="aux", value=15)
    ipc.system.parameter_sets = [
        o.ParameterRedefSet(is_baseline=True, parameters=[chosen, other])
    ]
    with pytest.raises(ValueError, match="protected"):
        main.solve_system(SYS, 1, flow_ids=[CO2], parameter=P)
    chosen.is_protected = False
    main.solve_system(SYS, 1, flow_ids=[CO2], parameter=P)
    assert [r["parameters"][0]["value"] for r in ipc.setups] == [15] * 3
    assert [r["parameters"][1]["value"] for r in ipc.setups] == [2, 1.8, 2.2]


def test_reject_absent_receipt_scope_before_call(ipc, monkeypatch):
    monkeypatch.delenv("HARNESS_SYSTEM_DIR")
    with pytest.raises(ValueError):
        main.solve_system(SYS, 1)
    assert not ipc.calls
