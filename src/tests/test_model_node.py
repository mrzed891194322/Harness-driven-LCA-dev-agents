"""Node-level contract: originals -> mapping receipts -> new exchanges -> baseline."""

import hashlib
from pathlib import Path

import olca_schema as o
import pytest

from backend.lca import (
    mapping_receipts,
    model_contract,
    openlca_ledger,
    runner,
    workspace,
)
from backend.lca.control import Control
from backend.lca.output_evidence import directory
from backend.lca.planning import Plan, resolve
from backend.lca.storage import Project, atomic_json, load_json
from harness.tools.shared.control_openlca import connection, provider, system_solver
from tests.test_foreground_builder import MemoryDB, uid
from tests.test_mapping_actions import ok

ROOT = Path(__file__).resolve().parents[2]
COPY = "Test only"
METHOD = "aceb62eb-0e66-459a-9e11-d19e854e1cc5"


class ModelDB(MemoryDB):
    """One synthetic impact per supplied kWh. All IPC calls stay in memory."""

    def __init__(self):
        super().__init__()
        self.impact = o.Ref(id=uid(), name="Score", ref_unit="pt")
        self.entities[METHOD] = o.ImpactMethod(
            id=METHOD, name="Example", impact_categories=[self.impact]
        )
        self.disposed = False

    def rpc_call(self, method, params=None):
        if not method.startswith("result/"):
            return super().rpc_call(method, params)
        if method == "result/calculate":
            self.setup = params
            assert params["target"]["@id"] == self.writes[-1].id
            return {"@id": "baseline"}, None
        if method == "result/state":
            return {
                "@id": "baseline",
                "isReady": True,
                "error": "failed" if self.fault == "solve" else None,
            }, None
        if method == "result/dispose":
            self.disposed = True
            return {}, None
        qty = sum(
            e.amount
            for p in self.writes
            if isinstance(p, o.Process)
            for e in p.exchanges
            if e.flow.id == self.power["flow_id"]
        )
        if method == "result/total-flows":
            ref = o.Ref(id=self.air.id, name="Emission", category="Air", ref_unit="kg")
            return [
                o.EnviFlowValue(
                    envi_flow=o.EnviFlow(flow=ref, is_input=False), amount=qty / 2
                ).to_dict()
            ], None
        if method == "result/total-impacts":
            return [
                o.ImpactValue(impact_category=self.impact, amount=qty).to_dict()
            ], None
        raise AssertionError(method)


@pytest.fixture
def task(tmp_path, monkeypatch, request):
    archive = Project(tmp_path, "factory")
    raw = b"prep 10 kWh\nfinish 5 kWh\nIntermediate 3 kg\nProduct 2 kg\nOther 4 kg\n"
    folder = archive.path / "sources" / "meter"
    atomic_json(
        folder / "info.json",
        dict(
            id="meter",
            name="meter.txt",
            sha256=hashlib.sha256(raw).hexdigest(),
            note="",
            size=len(raw),
        ),
    )
    (folder / "raw").write_bytes(raw)
    fields = dict(
        target="Product 2 kg",
        boundary="Selected meters",
        database=COPY,
        process_type="UNIT_PROCESS",
    )
    if getattr(request, "param", True):
        fields["impact_method_id"] = METHOD
    plan = Plan(workflow="model", fields=fields, source_ids=["meter"])
    resolved = resolve(ROOT, archive, plan)
    p = workspace.stage(tmp_path, archive, resolved, "trial")
    spec, initial = runner._spec(p, resolved, dict(id="trial"))
    p.start("model", spec["owner"], initial)
    (tmp_path / "turn").mkdir()
    c = Control(p, spec, "editor", tmp_path / "turn")
    db = ModelDB()
    for module in (connection, provider, system_solver):
        monkeypatch.setattr(module, "create_ipc_client", lambda *a: db)
    monkeypatch.setenv("LCA_IPC_LOCK_ROOT", str(tmp_path / "locks"))
    pf = mapping_receipts.directory(p, "trial")
    pf.mkdir(parents=True)
    monkeypatch.setenv("HARNESS_PROVIDER_DIR", str(pf))
    rec = provider.with_receipt(provider.inspect_provider)(
        "localhost", 1, db.power["provider"], db.power["flow_id"], ""
    )
    return c, db, rec["provider_receipt_id"], archive


def prepare(task, *, missing=False):
    c, db, rid, archive = task
    ok(c, "read")
    ok(
        c,
        "edit",
        path="",
        fields={
            "processes": [
                dict(
                    id="p",
                    product="Intermediate",
                    reference_quantity=3,
                    unit="kg",
                    ref="meter#L3",
                ),
                dict(
                    id="f",
                    product="Product",
                    reference_quantity=2,
                    unit="kg",
                    ref="meter#L4",
                ),
            ],
            "reference_process_id": "f",
            "links": [
                dict(
                    id="link",
                    process="f",
                    kind="internal",
                    provider="p",
                    direction="input",
                    quantity=3,
                    unit="kg",
                    ref="meter#L3",
                )
            ],
        },
    )
    for i, (pid, q) in enumerate([("p", 10), ("f", 5)], 1):
        ok(
            c,
            "map_record",
            id=pid + "-power",
            process=pid,
            flow="power",
            reason="meter",
            observations=[dict(source="S1", line=i, value=q, unit="kWh")],
        )
        if not (missing and i == 2):
            ok(
                c,
                "map_select",
                id=pid + "-power",
                receipt=rid,
                state="matched",
                reason="meter at plant",
                basis_quote="@flow_name",
                boundary="clear",
                fulfillment="not_required",
            )
    ok(
        c,
        "map_summary",
        reference_flow=dict(
            name="Product", observation=dict(source="S1", line=4, value=2, unit="kg")
        ),
    )
    ok(c, "read")
    return c


@pytest.mark.parametrize("task", [True, False], indirect=True)
def test_model_delivery(task, tmp_path):
    c, db, rid, archive = task
    assert "build_model" in c.tools and "map_select" in c.tools
    for name in ("search", "reviewer"):
        other = Control(c.project, c.spec, name, tmp_path / name)
        assert other.call("build_model") == Control.denied()
    prepare(task)
    assert not c.call("deliver")["ok"]  # a completed match list is not a model
    result = ok(c, "build_model")
    assert db.disposed and db.setup["amount"] == 2 and len(db.writes) == 5
    assert result["exchanges"] == 3 and result["inventory"] == 1
    # The index is durable even before delivery. Linked background providers
    # and flows are visible in the model but have no creation events.
    journal = openlca_ledger.preview(archive)
    assert (
        journal["allowed"] is False
        and "database_identity_unknown" in journal["blockers"]
    )
    created = journal["runs"]["trial"]["objects"]
    assert [item["id"] for item in created] == [item.id for item in db.writes]
    assert all(item["readback_verified"] for item in created)
    assert not set(db.power.values()).intersection(item["id"] for item in created)
    assert not c.project._file("openLCA.json").exists()
    assert not c.call("build_model")["ok"] and len(db.writes) == 5
    assert ok(c, "validate")["valid"]
    assert ok(c, "deliver")["accepted"]
    workspace.publish(c.project, archive, "trial", 1)
    doc = archive.version("model", "v1")
    manifest = archive.receipt("trial--0")
    assert (
        manifest["build"]["status"] == "verified" and manifest["provider_receipts"][rid]
    )
    assert len(manifest["accounting"]) == 2
    assert [e["phase"] for e in manifest["build"]["events"]] == [
        "intent",
        "created",
        "verified",
    ] * len(db.writes)
    assert (
        manifest["systems"][result["system_receipt_id"]]["inventory"]
        == doc["inventory"]
    )
    assert doc["inventory"][0]["quantity"] == 7.5
    if "impact_method_id" in c.spec["metadata"]["plan_fields"]:
        assert doc["impacts"][0]["quantity"] == 15
    else:
        assert not doc["impacts"]
    assert load_json(archive._file("records/trial--0/build.json")) == manifest["build"]
    assert openlca_ledger.preview(archive) == journal
    with pytest.raises(ValueError, match="父版本摘要"):
        workspace.stage(
            tmp_path,
            archive,
            dict(output="model", baseline="v1", parent_digest="bad"),
            "again",
        )


@pytest.mark.parametrize("task", [False], indirect=True)
def test_cannot_add_unplanned_method(task):
    c = prepare(task)
    change(c, "/context/impact_method_id", METHOD)
    assert not c.call("build_model")["ok"] and not task[1].writes


def test_missing_no_writes(task):
    c = prepare(task, missing=True)
    assert not c.call("build_model")["ok"] and not task[1].writes
    assert ok(c, "deliver")["accepted"]
    draft = c.project.version("model", "v1")
    assert draft["coverage"] == "partial" and draft["gaps"]
    assert "solver" not in draft and "product_system" not in draft


def test_build_model_uses_current_database(task, monkeypatch):
    c = prepare(task)
    db, archive = task[1], task[3]
    put = db.put

    def checked_put(obj):
        # Each new UUID must have a durable intent *before* the IPC write.
        entry = openlca_ledger.preview(archive)["runs"]["trial"]
        assert entry["pending_intents"][0]["id"] == obj.id
        assert [o["id"] for o in entry["objects"]] == [o.id for o in db.writes]
        assert all(o["readback_verified"] for o in entry["objects"])
        return put(obj)

    monkeypatch.setattr(db, "put", checked_put)
    ok(c, "build_model")
    log = load_json(model_contract.build_path(c))
    assert log["status"] == "verified"
    assert log["database"] == COPY
    assert task[1].writes


@pytest.mark.parametrize("after_first_read", [False, True])
def test_native_disconnect_preserves_unverified_system_id(
    task, monkeypatch, after_first_read
):
    from harness.tools.shared.control_openlca import foreground_builder

    c = prepare(task)
    db, archive = task[1], task[3]
    sid = uid()

    def native(root, config, category, *, record):
        record(dict(phase="created", id=sid))
        if after_first_read:
            record(dict(phase="first_read", id=sid, observed_category=None))
        raise ConnectionError("lost IPC")

    monkeypatch.setattr(foreground_builder, "prepare_system", lambda *a, **kw: None)
    monkeypatch.setattr(db, "create_categorized_product_system", native, raising=False)
    assert not c.call("build_model")["ok"]
    view = openlca_ledger.preview(archive)
    entry = view["runs"]["trial"]
    assert entry["status"] == "check_required" and not view["allowed"]
    assert not entry["pending_intents"]
    system = entry["objects"][-1]
    assert system["id"] == sid and not system["readback_verified"]
    assert ("first_category" in system) == after_first_read
    assert ("trial:first_category_mismatch" in view["blockers"]) == after_first_read
    assert not c.call("build_model")["ok"]
    assert openlca_ledger.preview(archive) == view


def test_category_changed_before_first_write(task, monkeypatch):
    from harness.tools.shared.control_openlca import foreground_builder

    c = prepare(task)
    # Config switched after the host established the run scope.
    category = foreground_builder.locked_category()
    monkeypatch.setattr(
        foreground_builder, "locked_category", lambda: category + "/other"
    )
    assert not c.call("build_model")["ok"] and not task[1].writes
    assert not task[3]._file("openLCA.json").exists()


def change(c, path, value):
    # Inject an inconsistent snapshot below Schema Editor so build and delivery
    # still have to reject it even when the editor already prevents the edit.
    updated = c.project.edit(
        c.spec["key"],
        c.spec["owner"],
        c.revision,
        [dict(op="add", path=path, value=value)],
        "fault-injection",
    )
    c.revision = updated["revision"]


@pytest.mark.parametrize(
    "path,value",
    [
        ("/links/0/quantity", 4),
        ("/links/0/provider", "f"),
        ("/data/items/1/process", "missing"),
        ("/data/items/1/parent_id", "p-power"),
        ("/reference_flow/quantity", 1),
        ("/processes/0/ref", "unbound#L1"),
        ("/context/database", "other"),
        ("/context/impact_method_id", uid()),
        ("/data/items/0/quantity", 12),
        ("/data/items/0/selected", uid()),
        ("/links/0/id", "p-power"),
    ],
)
def test_contradiction_prevents_first_write(task, path, value):
    c = prepare(task)
    change(c, path, value)
    assert not c.call("build_model")["ok"] and task[1].writes == []


@pytest.mark.parametrize(
    "fault", ["timeout", "wrong_provider", "redistribute", "solve"]
)
def test_uncertain_never_retries(task, tmp_path, fault):
    c = prepare(task)
    db = task[1]
    db.fault = fault
    assert not c.call("build_model")["ok"]
    count = len(db.writes)
    assert (
        count and load_json(model_contract.build_path(c))["status"] == "check_required"
    )
    assert not c.call("build_model")["ok"] and len(db.writes) == count
    assert not c.call("deliver")["ok"]
    with pytest.raises(ValueError, match="写库记录"):
        workspace.stage(
            tmp_path, task[3], {"restart_of": "trial", "output": "model"}, "next"
        )
    assert task[3]._file("records/trial--0/build.json").is_file()
    journal = openlca_ledger.preview(task[3])
    assert journal["allowed"] is False and "trial:check_required" in journal["blockers"]
    if fault == "timeout":
        entry = journal["runs"]["trial"]
        assert not entry["objects"]
        assert entry["pending_intents"][0]["id"] == db.writes[0].id


@pytest.mark.parametrize(
    "path,value",
    [
        ("/data/items/0/process", "f"),
        ("/product_system/exchanges/0/quantity", 99),
        ("/inventory/0/quantity", 8),
        ("/impacts/0/quantity", 12),
        ("/solver/amount", 10),
        ("/solver/system_receipt_id", "system_" + "b" * 24),
    ],
)
def test_cannot_reuse_or_replace_verified_results(task, path, value):
    c = prepare(task)
    ok(c, "build_model")
    change(c, path, value)
    assert not c.call("deliver")["ok"]


def test_missing_host_receipt(task):
    c = prepare(task)
    rid = ok(c, "build_model")["system_receipt_id"]
    (directory(c.project, "trial") / (rid + ".json")).unlink()
    assert not c.call("deliver")["ok"]


def test_stale_draft(task, tmp_path):
    c = prepare(task)
    other = Control(c.project, c.spec, "editor", tmp_path / "second")
    ok(other, "read")
    change(c, "/data/items/0/reason", "updated reason")
    assert not other.call("build_model")["ok"] and not task[1].writes
