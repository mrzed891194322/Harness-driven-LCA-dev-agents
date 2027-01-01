"""Create-only foreground tests using the real olca-schema/olca-ipc codec offline."""

from uuid import uuid4

import olca_ipc
import olca_schema as o
import pytest

from harness.tools.shared.control_openlca.category import locked_category
from harness.tools.shared.control_openlca.foreground_builder import build, same_unit


def uid():
    return str(uuid4())


class MemoryDB(olca_ipc.Client):
    """Only the in-memory RPCs below are available. No HTTP client is created."""

    def __init__(self):
        self.entities = {}
        self.writes = []
        self.fault = None
        self.groups = {}
        for name in ["kg", "m3", "item", "kWh"]:
            unit = o.Unit(id=uid(), name=name, is_ref_unit=True, conversion_factor=1)
            group = o.UnitGroup(id=uid(), name=name, units=[unit])
            prop = o.FlowProperty(id=uid(), name=name, unit_group=group.to_ref())
            group.default_flow_property = prop.to_ref()
            self.groups[name] = group
            self.entities.update({obj.id: obj for obj in [group, prop]})
        self.power = self.supplier("kWh", o.FlowType.PRODUCT_FLOW)
        self.waste = self.supplier("kg", o.FlowType.WASTE_FLOW)
        self.air = o.Flow(
            id=uid(),
            name="Emission",
            flow_type=o.FlowType.ELEMENTARY_FLOW,
            category="Emissions/air",
            flow_properties=[
                o.FlowPropertyFactor(
                    flow_property=self.groups["kg"].default_flow_property,
                    conversion_factor=1,
                    is_ref_flow_property=True,
                )
            ],
        )
        self.entities[self.air.id] = self.air

    def supplier(self, unit, flow_type):
        flow = o.Flow(id=uid(), name=unit, flow_type=flow_type)
        group = self.groups[unit]
        ex = o.Exchange(
            internal_id=1,
            flow=flow.to_ref(),
            amount=1,
            unit=group.units[0].to_ref(),
            flow_property=group.default_flow_property,
            is_input=flow_type == o.FlowType.WASTE_FLOW,
            is_quantitative_reference=True,
        )
        proc = o.Process(
            id=uid(),
            name="Supply",
            process_type=o.ProcessType.UNIT_PROCESS,
            exchanges=[ex],
        )
        self.entities.update({flow.id: flow, proc.id: proc})
        return {"provider": proc.id, "flow_id": flow.id}

    def get(self, model_type, uid=None, name=None):
        return super().get(model_type, uid) if uid in self.entities else None

    def rpc_call(self, method, params=None):
        if method == "data/get/all":
            return [
                v.to_dict()
                for v in self.entities.values()
                if type(v).__name__ == params["@type"]
            ], None
        if method == "data/get":
            obj = self.entities[params["@id"]]
            assert type(obj).__name__ == params["@type"]
            return obj.to_dict(), None
        if method == "data/put":
            obj = getattr(o, params["@type"]).from_dict(params)
            assert params["category"] == locked_category()
            assert obj.id not in self.entities
            self.writes.append(obj)
            self.entities[obj.id] = obj
            if isinstance(obj, o.Process):
                assert all(
                    ex.default_provider is None
                    or ex.default_provider.id in self.entities
                    for ex in obj.exchanges
                )
                if self.fault == "quantity":
                    obj.exchanges[1].amount += 1
                if self.fault == "direction":
                    obj.exchanges[1].is_input = False
                if self.fault == "property":
                    obj.exchanges[0].flow_property = self.groups[
                        "item"
                    ].default_flow_property
            if self.fault == type(obj).__name__ + "_category":
                obj.category = None
            if isinstance(obj, o.ProductSystem):
                assert all(p.id in self.entities for p in obj.processes)
                if self.fault == "redistribute":
                    ex1, ex2 = [
                        ex
                        for p in self.writes
                        if isinstance(p, o.Process)
                        for ex in p.exchanges
                        if ex.default_provider
                        and ex.default_provider.id == self.power["provider"]
                    ]
                    ex1.amount -= 2
                    ex2.amount += 2
                if self.fault == "wrong_provider":
                    obj.process_links[0].provider = o.Ref(
                        id=uid(), name="Unselected provider"
                    )
                if self.fault == "duplicate":
                    obj.process_links.append(obj.process_links[0])
                if self.fault == "target":
                    obj.target_amount = 100
            if self.fault == "timeout":
                raise TimeoutError("response lost")
            return obj.to_ref().to_dict(), None
        raise AssertionError(method)


@pytest.fixture
def setup():
    db = MemoryDB()
    plan = {
        "name": "Wash line",
        "reference_process_id": "finish",
        "processes": [
            dict(
                id="finish", product="Washed material", reference_quantity=2, unit="kg"
            ),
            dict(id="prep", product="Wash water", reference_quantity=1, unit="m³"),
        ],
        "exchanges": [
            dict(
                id="P1",
                process="prep",
                kind="external",
                direction="input",
                quantity=10,
                unit="kWh",
                **db.power,
            ),
            dict(
                id="P2",
                process="finish",
                kind="external",
                direction="input",
                quantity=5,
                unit="kWh",
                **db.power,
            ),
            dict(
                id="W",
                process="finish",
                kind="internal",
                direction="input",
                quantity=2,
                unit="m³",
                provider="prep",
            ),
            dict(
                id="A",
                process="prep",
                kind="elementary",
                direction="output",
                quantity=0.3,
                unit="kg",
                flow_id=db.air.id,
                compartment=db.air.category,
            ),
            dict(
                id="S",
                process="finish",
                kind="waste",
                direction="output",
                quantity=0.1,
                unit="kg",
                **db.waste,
            ),
        ],
    }
    return db, plan, []


@pytest.mark.parametrize("basis", ["kg", "item", "m³"])
def test_assembly(setup, basis):
    db, plan, events = setup
    plan["processes"][0]["unit"] = basis
    receipt = build(db, "offline", plan, events.append)
    assert receipt["target_amount"] == 2 and same_unit(receipt["target_unit"], basis)
    assert all(e["category"] == locked_category() for e in events)
    assert len(db.writes) == 5
    assert [r["phase"] for r in events] == ["intent", "created", "verified"] * 5
    assert [r["id"] for r in events[2::3]] == [obj.id for obj in db.writes]
    assert (
        receipt["graph"]["status"] == "success" and receipt["graph"]["total_edges"] == 4
    )
    ids = receipt["process_ids"]
    assert receipt["reference_process_id"] == ids["finish"]
    rows = {row["id"]: row for row in receipt["exchanges"]}
    assert rows["P1"]["process_id"] == ids["prep"] and rows["P1"]["quantity"] == 10
    assert rows["P2"]["process_id"] == ids["finish"] and rows["P2"]["quantity"] == 5
    assert (
        rows["P1"]["provider_id"] == rows["P2"]["provider_id"] == db.power["provider"]
    )
    assert rows["W"]["provider_id"] == ids["prep"] and rows["W"]["unit"] == "m3"
    assert rows["A"]["provider_id"] is None and rows["A"]["direction"] == "output"
    assert (
        rows["S"]["provider_id"] == db.waste["provider"]
        and rows["S"]["direction"] == "output"
    )


@pytest.mark.parametrize(
    "index,change",
    [
        (0, {"unit": "MJ"}),
        (0, {"process_type": "LCI_RESULT"}),
        (1, {"quantity": float("nan")}),
        (1, {"id": "P1"}),
        (2, {"provider": "finish"}),
        (2, {"unit": "kg"}),
        (2, {"provider": "unknown"}),
        (3, {"compartment": "Emissions/water"}),
        (3, {"unit": "m3"}),
        (4, {"direction": "input"}),
        (4, {"flow_id": uid()}),
    ],
)
def test_fail_before_writing(setup, index, change):
    db, plan, events = setup
    plan["exchanges"][index].update(change)
    with pytest.raises(ValueError):
        build(db, "offline", plan, events.append)
    assert not db.writes and not events


def test_unconnected_before_writing(setup):
    db, plan, events = setup
    del plan["exchanges"][2]
    with pytest.raises(ValueError, match="未连接"):
        build(db, "offline", plan, events.append)
    assert not db.writes and not events


@pytest.mark.parametrize(
    "fault",
    [
        "direction",
        "quantity",
        "property",
        "wrong_provider",
        "duplicate",
        "target",
        "redistribute",
        "Flow_category",
        "Process_category",
        "ProductSystem_category",
    ],
)
def test_wrong_readback(setup, fault):
    db, plan, events = setup
    db.fault = fault
    with pytest.raises(ValueError):
        build(db, "offline", plan, events.append)
    assert len(events) == 3 * len(db.writes) - 1
    assert events[-1]["phase"] == "created"


def test_lost_put_response_stops_after_one_intent(setup):
    db, plan, events = setup
    db.fault = "timeout"
    with pytest.raises(TimeoutError):
        build(db, "offline", plan, events.append)
    assert len(db.writes) == len(events) == 1
    assert events[0]["phase"] == "intent" and events[0]["id"] == db.writes[0].id


def test_no_write_without_intent_record(setup):
    db, plan, events = setup

    def stop(_):
        raise PermissionError("database changed")

    with pytest.raises(PermissionError):
        build(db, "offline", plan, stop)
    assert not db.writes


def test_same_provider_same_quantity_not_deduplicated(setup):
    db, plan, events = setup
    plan["exchanges"].append({**plan["exchanges"][1], "id": "P3"})
    receipt = build(db, "offline", plan, events.append)
    rows = {e["id"]: e for e in receipt["exchanges"]}
    a, b = rows["P2"], rows["P3"]
    assert a["exchange_id"] != b["exchange_id"]
    assert a["provider_id"] == b["provider_id"]
    assert a["process_id"] == b["process_id"]
    assert a["quantity"] == b["quantity"] == 5


def test_invalid_supply_unit_id_before_first_write(setup):
    db, plan, events = setup
    db.entities[db.power["provider"]].exchanges[0].unit.id = uid()
    with pytest.raises(ValueError, match="供方单位"):
        build(db, "offline", plan, events.append)
    assert not db.writes and not events


def test_avoided_provider_prevents_write(setup):
    db, plan, events = setup
    db.entities[db.power["provider"]].exchanges[0].is_avoided_product = True
    with pytest.raises(ValueError, match="positive reference product"):
        build(db, "offline", plan, events.append)
    assert not db.writes and not events


def test_single_process_with_three_separate_exchanges(setup):
    db, plan, events = setup
    plan["processes"] = plan["processes"][:1]
    plan["exchanges"] = [
        {**plan["exchanges"][1], "id": f"M{i}", "quantity": qty}
        for i, qty in enumerate((2.0, 1.0, 2.0))
    ]
    receipt = build(db, "offline", plan, events.append)
    assert [e["quantity"] for e in receipt["exchanges"]] == [2, 1, 2]
    assert [e["exchange_id"] for e in receipt["exchanges"]] == [2, 3, 4]
    assert receipt["graph"]["total_nodes"] == 2
    assert receipt["graph"]["total_edges"] == 3
    assert len(db.writes) == 3


def _consume(db, consumer, source):
    process = db.entities[consumer["provider"]]
    process.exchanges.append(
        o.Exchange(
            internal_id=len(process.exchanges) + 1,
            flow=db.entities[source["flow_id"]].to_ref(),
            amount=1,
            is_input=True,
            default_provider=db.entities[source["provider"]].to_ref(),
        )
    )


def test_supply_cycle_and_repeated_consumption_are_preserved(setup):
    db, plan, events = setup
    upstream = db.supplier("kg", o.FlowType.PRODUCT_FLOW)
    _consume(db, db.power, upstream)
    _consume(db, db.power, upstream)
    _consume(db, upstream, db.power)
    prior = {key: obj.to_dict() for key, obj in db.entities.items()}
    receipt = build(db, "offline", plan, events.append)
    assert receipt["graph"]["total_edges"] == 7
    assert receipt["graph"]["total_nodes"] == 5
    assert all(db.entities[k].to_dict() == v for k, v in prior.items())
    assert not set(prior).intersection(obj.id for obj in db.writes)


def test_background_link_loss_after_put_is_detected(setup, monkeypatch):
    db, plan, events = setup
    _consume(db, db.power, db.supplier("kg", o.FlowType.PRODUCT_FLOW))
    rpc = db.rpc_call

    def drop(method, params=None):
        if method == "data/put" and params["@type"] == "ProductSystem":
            params["processLinks"] = [
                link
                for link in params["processLinks"]
                if link["process"]["@id"] != db.power["provider"]
            ]
        return rpc(method, params)

    monkeypatch.setattr(db, "rpc_call", drop)
    with pytest.raises(ValueError):
        build(db, "offline", plan, events.append)
    assert events[-1]["phase"] == "created" and events[-1]["kind"] == "ProductSystem"


def test_deep_supply_chain_no_python_recursion(setup):
    db, plan, events = setup
    consumer = db.power
    for _ in range(1100):
        supplier = db.supplier("kg", o.FlowType.PRODUCT_FLOW)
        _consume(db, consumer, supplier)
        consumer = supplier
    receipt = build(db, "offline", plan, events.append)
    assert receipt["graph"]["total_edges"] == 1104
    assert len(db.writes) == 5


@pytest.mark.parametrize("fault", ["missing", "unrelated", "ambiguous", "timeout"])
def test_unresolved_background_or_budget_exhaustion_stops_before_writing(
    setup, fault, monkeypatch
):
    from harness.tools.shared.control_openlca import system_links

    db, plan, events = setup
    supplier = db.supplier("kg", o.FlowType.PRODUCT_FLOW)
    _consume(db, db.power, supplier)
    if fault == "missing":
        del db.entities[supplier["provider"]]
    if fault == "unrelated":
        db.entities[db.power["provider"]].exchanges[-1].default_provider = db.entities[
            db.waste["provider"]
        ].to_ref()
    if fault == "ambiguous":
        db.entities[db.power["provider"]].exchanges[-1].default_provider = None
        monkeypatch.setattr(
            db,
            "get_providers",
            lambda flow: [
                o.TechFlow(
                    flow=flow, provider=o.Ref(id=uid(), ref_type=o.RefType.Process)
                )
                for _ in range(2)
            ],
        )
    if fault == "timeout":
        monkeypatch.setattr(system_links, "product_system_read_sec", lambda: 0.0)
    with pytest.raises(ValueError):
        build(db, "offline", plan, events.append)
    assert not db.writes and not events


def test_custom_scope_sent_on_first_write_and_ledger_event(
    setup, tmp_path, monkeypatch
):
    from harness.tools.shared.control_openlca import category

    db, plan, events = setup
    cfg = tmp_path / "config.toml"
    cfg.write_text('[openlca]\nproject_category="sandbox/项目 A"', encoding="utf8")
    monkeypatch.setattr(category, "_CONFIG", cfg)
    build(db, "offline", plan, events.append)
    assert all(obj.category == "sandbox/项目 A" for obj in db.writes)
    assert all(event["category"] == "sandbox/项目 A" for event in events)


def test_server_linking_defers_deep_background_and_categorizes_system(setup):
    from harness.tools.shared.control_openlca.system_links import prepare_system

    db, plan, events = setup
    upstream = db.supplier("kg", o.FlowType.PRODUCT_FLOW)
    deep = db.supplier("kg", o.FlowType.PRODUCT_FLOW)
    _consume(db, db.power, upstream)
    _consume(db, upstream, deep)
    deep_id = deep["provider"]
    fetched = []
    orig_get = db.get

    def tracking_get(model_type, uid=None, name=None):
        if model_type is o.Process and uid:
            fetched.append(uid)
        return orig_get(model_type, uid, name)

    def create_cat_ps(root, config, category, *, record):
        assert root.category == category == locked_category()
        assert deep_id not in fetched
        full = prepare_system(db, root, root.exchanges[0], category)
        db.writes.append(full)
        db.entities[full.id] = full
        record(dict(phase="created", id=full.id))
        record(dict(phase="first_read", id=full.id, observed_category=None))
        return full.id

    db.get = tracking_get
    db.create_categorized_product_system = create_cat_ps
    receipt = build(db, "offline", plan, events.append)
    # Preflight must not have traversed deep background before writing
    assert receipt["graph"]["total_edges"] == 6
    ps_events = [e for e in events if e["kind"] == "ProductSystem"]
    assert [e["phase"] for e in ps_events] == [
        "intent",
        "created",
        "first_read",
        "verified",
    ]
    assert ps_events[0]["id"] is None
    assert all(e["id"] == receipt["product_system_id"] for e in ps_events[1:])
    assert ps_events[2]["observed_category"] is None
    assert all(e["category"] == locked_category() for e in events)
    assert db.entities[receipt["product_system_id"]].category == locked_category()


def test_server_linking_still_blocks_missing_direct_provider_before_writing(setup):
    db, plan, events = setup
    db.create_categorized_product_system = lambda *a, **kw: (_ for _ in ()).throw(
        AssertionError("must not call server linker on invalid direct provider")
    )
    del db.entities[db.power["provider"]]
    with pytest.raises(ValueError):
        build(db, "offline", plan, events.append)
    assert not db.writes and not events
