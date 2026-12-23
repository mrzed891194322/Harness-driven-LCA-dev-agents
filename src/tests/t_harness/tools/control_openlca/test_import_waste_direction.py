"""Unit tests for openLCA waste-treatment & product flow direction validation."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import olca_schema
import pytest

from harness.tools.shared.control_openlca import importer as imp
from harness.tools.shared.control_openlca import readonly as ro
from harness.tools.shared.control_openlca.lci_inventory import (
    _lci_semantic_errors,
    _sort_inventory_for_import,
    load_lci_inventory,
)

CAT = "202606-harness-agent-LCA"

# Synthetic UUIDs modeled on BIO1 (MSW sanitary landfill, WW market, MSW market, ELE)
FG_SERVICE_FLOW = "b10e00a1-0001-4000-8000-000000000001"
FG_GROSS_PROC = "b10e0100-0010-4000-8000-000000000010"
FG_GROSS_PS = "b10e0200-0020-4000-8000-000000000020"
FG_SEED_FLOW = "b10e00a2-0002-4000-8000-000000000002"
FG_SEED_TREAT_PROC = "b10e0105-0015-4000-8000-000000000015"

MSW_FLOW = "27da8130-82ba-485c-a800-b89efdcb0491"
WW_FLOW = "e8a51ec1-60cb-4ead-a948-ad1142c61918"
ELE_FLOW = "759b89bd-3aa6-42ad-b767-5bb9ef5d331d"
CO2_FLOW = "349b29d1-3e58-4c66-98b9-9d1a076efd2e"

LANDFILL_PROC = "bef08c22-1111-4000-8000-000000000001"
MSW_MARKET_PROC = "a9df3eaa-af4e-337a-bd8b-ca63c7aadc2c"
WW_MARKET_PROC = "d923b7a1-b80d-3752-9bf5-ae69a8dffd9e"
ELE_MARKET_PROC = "18153b34-950c-3fe6-8d4c-b404e6a2037a"
CONCRETE_PROC = "cccccccc-1111-4000-8000-000000000002"
ELE_CONSUMER_PROC = "eeeeeeee-1111-4000-8000-000000000003"
AVOIDED_PROC = "aaaaaaaa-1111-4000-8000-000000000004"


def _make_exchange(
    *,
    internal_id: int,
    flow_id: str,
    flow_name: str,
    flow_type: olca_schema.FlowType,
    is_input: bool,
    unit_name: str = "kg",
    prop_name: str = "Mass",
    is_qr: bool = False,
    is_avoided: bool = False,
    default_provider_id: str | None = None,
    amount: float = 1.0,
) -> olca_schema.Exchange:
    ex = olca_schema.Exchange(
        internal_id=internal_id,
        is_input=is_input,
        is_quantitative_reference=is_qr,
        is_avoided_product=is_avoided,
        amount=amount,
        flow=olca_schema.Ref(
            id=flow_id,
            name=flow_name,
            flow_type=flow_type,
        ),
        unit=olca_schema.Ref(id=f"u-{unit_name}", name=unit_name),
        flow_property=olca_schema.Ref(id=f"p-{prop_name}", name=prop_name),
    )
    if default_provider_id is not None:
        ex.default_provider = olca_schema.Ref(id=default_provider_id)
    return ex


def _make_process(
    process_id: str,
    name: str,
    exchanges: list[olca_schema.Exchange],
    *,
    category: str = "ecoinvent 3.11",
    location_name: str = "RoW",
    process_type: olca_schema.ProcessType = olca_schema.ProcessType.LCI_RESULT,
) -> olca_schema.Process:
    return olca_schema.Process(
        id=process_id,
        name=name,
        category=category,
        process_type=process_type,
        location=olca_schema.Ref(id=f"loc-{location_name}", name=location_name),
        exchanges=exchanges,
    )


class _Desc:
    def __init__(self, entity_id: str, name: str, category: str) -> None:
        self.id = entity_id
        self.name = name
        self.category = category


class _MockClient:
    """In-memory openLCA client with realistic ecoinvent-style background processes."""

    def __init__(
        self,
        *,
        landfill_process_type: olca_schema.ProcessType = olca_schema.ProcessType.LCI_RESULT,
    ) -> None:
        self.flows: dict[str, olca_schema.Flow] = {
            MSW_FLOW: olca_schema.Flow(
                id=MSW_FLOW,
                name="municipal solid waste",
                flow_type=olca_schema.FlowType.WASTE_FLOW,
            ),
            WW_FLOW: olca_schema.Flow(
                id=WW_FLOW,
                name="wastewater, average",
                flow_type=olca_schema.FlowType.WASTE_FLOW,
            ),
            ELE_FLOW: olca_schema.Flow(
                id=ELE_FLOW,
                name="electricity, medium voltage",
                flow_type=olca_schema.FlowType.PRODUCT_FLOW,
            ),
            CO2_FLOW: olca_schema.Flow(
                id=CO2_FLOW,
                name="Carbon dioxide, fossil",
                flow_type=olca_schema.FlowType.ELEMENTARY_FLOW,
            ),
        }
        self.processes: dict[str, olca_schema.Process] = {
            # Pure waste treatment: MSW ONLY as input (QR); no MSW output.
            LANDFILL_PROC: _make_process(
                LANDFILL_PROC,
                "treatment of municipal solid waste, sanitary landfill | Cutoff, U",
                [
                    _make_exchange(
                        internal_id=1,
                        flow_id=MSW_FLOW,
                        flow_name="municipal solid waste",
                        flow_type=olca_schema.FlowType.WASTE_FLOW,
                        is_input=True,
                        is_qr=True,
                        unit_name="kg",
                        prop_name="Mass",
                    ),
                    _make_exchange(
                        internal_id=2,
                        flow_id=CO2_FLOW,
                        flow_name="Carbon dioxide, fossil",
                        flow_type=olca_schema.FlowType.ELEMENTARY_FLOW,
                        is_input=False,
                        unit_name="kg",
                        prop_name="Mass",
                    ),
                ],
                process_type=landfill_process_type,
            ),
            # Waste market: receives MSW as input (QR) and splits to downstream outputs.
            MSW_MARKET_PROC: _make_process(
                MSW_MARKET_PROC,
                "market for municipal solid waste | Cutoff, U",
                [
                    _make_exchange(
                        internal_id=1,
                        flow_id=MSW_FLOW,
                        flow_name="municipal solid waste",
                        flow_type=olca_schema.FlowType.WASTE_FLOW,
                        is_input=True,
                        is_qr=True,
                        unit_name="kg",
                        prop_name="Mass",
                    ),
                    _make_exchange(
                        internal_id=2,
                        flow_id=MSW_FLOW,
                        flow_name="municipal solid waste",
                        flow_type=olca_schema.FlowType.WASTE_FLOW,
                        is_input=False,
                        unit_name="kg",
                        prop_name="Mass",
                    ),
                ],
            ),
            # Wastewater market: receives WW as input (QR, m3) and splits to treatment outputs.
            WW_MARKET_PROC: _make_process(
                WW_MARKET_PROC,
                "market for wastewater, average | Cutoff, U",
                [
                    _make_exchange(
                        internal_id=1,
                        flow_id=WW_FLOW,
                        flow_name="wastewater, average",
                        flow_type=olca_schema.FlowType.WASTE_FLOW,
                        is_input=True,
                        is_qr=True,
                        unit_name="m3",
                        prop_name="Volume",
                    ),
                    _make_exchange(
                        internal_id=2,
                        flow_id=WW_FLOW,
                        flow_name="wastewater, average",
                        flow_type=olca_schema.FlowType.WASTE_FLOW,
                        is_input=False,
                        unit_name="m3",
                        prop_name="Volume",
                    ),
                ],
            ),
            # Normal product provider: outputs electricity (PRODUCT_FLOW).
            ELE_MARKET_PROC: _make_process(
                ELE_MARKET_PROC,
                "market for electricity, medium voltage | Cutoff, U",
                [
                    _make_exchange(
                        internal_id=1,
                        flow_id=ELE_FLOW,
                        flow_name="electricity, medium voltage",
                        flow_type=olca_schema.FlowType.PRODUCT_FLOW,
                        is_input=False,
                        is_qr=True,
                        unit_name="kWh",
                        prop_name="Energy",
                    ),
                ],
                location_name="CO",
            ),
            # Waste generator (NOT a treatment provider): only outputs MSW.
            CONCRETE_PROC: _make_process(
                CONCRETE_PROC,
                "concrete production, 25MPa | Cutoff, U",
                [
                    _make_exchange(
                        internal_id=1,
                        flow_id=MSW_FLOW,
                        flow_name="municipal solid waste",
                        flow_type=olca_schema.FlowType.WASTE_FLOW,
                        is_input=False,
                        unit_name="kg",
                        prop_name="Mass",
                    ),
                ],
            ),
            # Product consumer (NOT a product provider): only inputs electricity.
            ELE_CONSUMER_PROC: _make_process(
                ELE_CONSUMER_PROC,
                "electricity consumer process | Cutoff, U",
                [
                    _make_exchange(
                        internal_id=1,
                        flow_id=ELE_FLOW,
                        flow_name="electricity, medium voltage",
                        flow_type=olca_schema.FlowType.PRODUCT_FLOW,
                        is_input=True,
                        unit_name="kWh",
                        prop_name="Energy",
                    ),
                ],
            ),
            # Avoided product only: NOT a valid provider.
            AVOIDED_PROC: _make_process(
                AVOIDED_PROC,
                "avoided-only process | Cutoff, U",
                [
                    _make_exchange(
                        internal_id=1,
                        flow_id=ELE_FLOW,
                        flow_name="electricity, medium voltage",
                        flow_type=olca_schema.FlowType.PRODUCT_FLOW,
                        is_input=False,
                        is_avoided=True,
                        unit_name="kWh",
                        prop_name="Energy",
                    ),
                ],
            ),
        }
        self.product_systems: dict[str, olca_schema.ProductSystem] = {}

    def get_descriptors(self, model_type):
        if model_type is olca_schema.Process:
            return [
                _Desc(p.id, p.name, p.category)
                for p in self.processes.values()
            ]
        if model_type is olca_schema.Flow:
            return [
                _Desc(f.id, f.name, "ecoinvent 3.11")
                for f in self.flows.values()
            ]
        return []

    def get(self, model_type, entity_id):
        if model_type is olca_schema.Process:
            return self.processes.get(entity_id)
        if model_type is olca_schema.Flow:
            return self.flows.get(entity_id)
        if model_type is olca_schema.ProductSystem:
            return self.product_systems.get(entity_id)
        return None

    def put(self, entity):
        if isinstance(entity, olca_schema.Process):
            self.processes[entity.id] = entity
        elif isinstance(entity, olca_schema.Flow):
            self.flows[entity.id] = entity
        elif isinstance(entity, olca_schema.ProductSystem):
            self.product_systems[entity.id] = entity
        return SimpleNamespace(id=entity.id)


def _write_lci(
    tmp_path: Path,
    extra_exchanges: list[dict],
    *,
    extra_flows: list[dict] | None = None,
    extra_processes: list[dict] | None = None,
    include_ps: bool = False,
) -> Path:
    root = tmp_path / "LCI"
    (root / "flows").mkdir(parents=True)
    (root / "processes").mkdir(parents=True)
    if include_ps:
        (root / "product_systems").mkdir(parents=True)

    service_flow = {
        "@context": "http://greendelta.github.io/olca-schema/context.jsonld",
        "@type": "Flow",
        "@id": FG_SERVICE_FLOW,
        "name": "batch management service",
        "category": CAT,
        "flowType": "PRODUCT_FLOW",
    }
    (root / "flows" / "service.json").write_text(
        json.dumps(service_flow), encoding="utf-8"
    )
    for idx, fl in enumerate(extra_flows or [], start=1):
        (root / "flows" / f"extra_{idx}.json").write_text(
            json.dumps(fl), encoding="utf-8"
        )

    base_exchanges = [
        {
            "@type": "Exchange",
            "internalId": 1,
            "isInput": False,
            "isQuantitativeReference": True,
            "amount": 1000.0,
            "flow": {"@type": "Flow", "@id": FG_SERVICE_FLOW, "name": "batch management service"},
            "unit": {"@type": "Unit", "name": "kg"},
        },
        *extra_exchanges,
    ]
    gross_proc = {
        "@context": "http://greendelta.github.io/olca-schema/context.jsonld",
        "@type": "Process",
        "@id": FG_GROSS_PROC,
        "name": "BIO1 GROSS",
        "category": CAT,
        "processType": "UNIT_PROCESS",
        "exchanges": base_exchanges,
    }
    (root / "processes" / "gross.json").write_text(
        json.dumps(gross_proc), encoding="utf-8"
    )
    for idx, pr in enumerate(extra_processes or [], start=1):
        (root / "processes" / f"extra_{idx}.json").write_text(
            json.dumps(pr), encoding="utf-8"
        )

    if include_ps:
        ps = {
            "@context": "http://greendelta.github.io/olca-schema/context.jsonld",
            "@type": "ProductSystem",
            "@id": FG_GROSS_PS,
            "name": "BIO1 GROSS PS",
            "category": CAT,
            "linkingMode": "explicit",
            "preferDefaultProviders": True,
            "refProcess": {"@type": "Process", "@id": FG_GROSS_PROC, "name": "BIO1 GROSS"},
            "expectedProcessIds": [FG_GROSS_PROC],
            "targetAmount": 1000.0,
        }
        (root / "product_systems" / "gross_ps.json").write_text(
            json.dumps(ps), encoding="utf-8"
        )
    return root


def _ex(
    internal_id: int,
    *,
    is_input: bool,
    flow_id: str,
    flow_name: str,
    provider_id: str | None = None,
    provider_name: str = "provider",
    amount: float = 10.0,
    unit: str = "kg",
) -> dict:
    item: dict = {
        "@type": "Exchange",
        "internalId": internal_id,
        "isInput": is_input,
        "isQuantitativeReference": False,
        "amount": amount,
        "flow": {"@type": "Flow", "@id": flow_id, "name": flow_name},
        "unit": {"@type": "Unit", "name": unit},
    }
    if provider_id is not None:
        item["defaultProvider"] = {
            "@type": "Process",
            "@id": provider_id,
            "name": provider_name,
        }
    return item


# ===========================================================================
# POSITIVE CASES: legitimate waste-treatment & product provider links
# ===========================================================================


def test_preflight_allows_sanitary_landfill_and_waste_markets_as_waste_outputs(tmp_path):
    lci_dir = _write_lci(
        tmp_path,
        [
            _ex(
                2,
                is_input=True,
                flow_id=ELE_FLOW,
                flow_name="electricity, medium voltage",
                provider_id=ELE_MARKET_PROC,
                amount=684.393,
                unit="kWh",
            ),
            _ex(
                3,
                is_input=False,
                flow_id=MSW_FLOW,
                flow_name="municipal solid waste",
                provider_id=LANDFILL_PROC,
                amount=924.168,
                unit="kg",
            ),
            _ex(
                4,
                is_input=False,
                flow_id=WW_FLOW,
                flow_name="wastewater, average",
                provider_id=WW_MARKET_PROC,
                amount=10.614,
                unit="m3",
            ),
        ],
    )
    result, _, _ = imp._inspect_import("127.0.0.1", 1, lci_dir, CAT, _MockClient())
    assert result["ok"] is True, result["errors"]
    assert result["errors"] == []

    by_provider = {
        c["provider_id"]: c for c in result["background_provider_checks"]
    }
    assert by_provider[LANDFILL_PROC]["output_flow_match"] is True
    assert by_provider[LANDFILL_PROC]["flow_type"] == "WASTE_FLOW"
    assert by_provider[LANDFILL_PROC]["provider_direction"] == "input"
    assert by_provider[LANDFILL_PROC]["provider_unit"]["name"] == "kg"

    assert by_provider[WW_MARKET_PROC]["output_flow_match"] is True
    assert by_provider[WW_MARKET_PROC]["flow_type"] == "WASTE_FLOW"
    assert by_provider[WW_MARKET_PROC]["provider_direction"] == "input"
    assert by_provider[WW_MARKET_PROC]["provider_unit"]["name"] == "m3"

    assert by_provider[ELE_MARKET_PROC]["output_flow_match"] is True
    assert by_provider[ELE_MARKET_PROC]["flow_type"] == "PRODUCT_FLOW"
    assert by_provider[ELE_MARKET_PROC]["provider_direction"] == "output"
    assert by_provider[ELE_MARKET_PROC]["provider_unit"]["name"] == "kWh"


def test_preflight_allows_msw_treatment_market_as_waste_output(tmp_path):
    lci_dir = _write_lci(
        tmp_path,
        [
            _ex(
                2,
                is_input=False,
                flow_id=MSW_FLOW,
                flow_name="municipal solid waste",
                provider_id=MSW_MARKET_PROC,
                amount=924.168,
                unit="kg",
            ),
        ],
    )
    result, _, _ = imp._inspect_import("127.0.0.1", 1, lci_dir, CAT, _MockClient())
    assert result["ok"] is True, result["errors"]
    check = result["background_provider_checks"][0]
    assert check["output_flow_match"] is True
    assert check["provider_direction"] == "input"
    assert check["provider_unit"]["name"] == "kg"


def test_explicit_product_system_links_waste_output_and_product_input(tmp_path):
    lci_dir = _write_lci(
        tmp_path,
        [
            _ex(
                2,
                is_input=True,
                flow_id=ELE_FLOW,
                flow_name="electricity, medium voltage",
                provider_id=ELE_MARKET_PROC,
                amount=684.393,
                unit="kWh",
            ),
            _ex(
                3,
                is_input=False,
                flow_id=MSW_FLOW,
                flow_name="municipal solid waste",
                provider_id=LANDFILL_PROC,
                amount=924.168,
                unit="kg",
            ),
            _ex(
                4,
                is_input=False,
                flow_id=WW_FLOW,
                flow_name="wastewater, average",
                provider_id=WW_MARKET_PROC,
                amount=10.614,
                unit="m3",
            ),
        ],
        include_ps=True,
    )
    client = _MockClient()
    result, inventory, targets = imp._inspect_import("127.0.0.1", 1, lci_dir, CAT, client)
    assert result["ok"] is True, result["errors"]

    _, imported, failed, deleted, errors = imp._execute_import(
        client, inventory, targets, CAT
    )
    assert (imported, failed, deleted, errors) == (3, 0, 0, [])

    ps = client.product_systems[FG_GROSS_PS]
    links = {
        (link.provider.id, link.process.id, link.flow.id, link.exchange.internal_id)
        for link in (ps.process_links or [])
    }
    assert links == {
        (ELE_MARKET_PROC, FG_GROSS_PROC, ELE_FLOW, 2),
        (LANDFILL_PROC, FG_GROSS_PROC, MSW_FLOW, 3),
        (WW_MARKET_PROC, FG_GROSS_PROC, WW_FLOW, 4),
    }


def test_unit_process_waste_provider_blocks_explicit_truncation(tmp_path):
    lci_dir = _write_lci(
        tmp_path,
        [
            _ex(
                2,
                is_input=False,
                flow_id=MSW_FLOW,
                flow_name="municipal solid waste",
                provider_id=LANDFILL_PROC,
                amount=924.168,
                unit="kg",
            ),
        ],
        include_ps=True,
    )
    client = _MockClient(landfill_process_type=olca_schema.ProcessType.UNIT_PROCESS)
    inventory, _ = load_lci_inventory(lci_dir)
    ps_item = next(i for i in inventory if i["entity_type"] == "ProductSystem")
    blocked, unit_ids, _ = imp._explicit_link_blocked_by_unit_process_providers(
        client, inventory, ps_item["data"]
    )
    assert blocked is True
    assert unit_ids == [LANDFILL_PROC]


def test_foreground_zero_burden_waste_input_does_not_require_provider(tmp_path):
    seed_flow = {
        "@context": "http://greendelta.github.io/olca-schema/context.jsonld",
        "@type": "Flow",
        "@id": FG_SEED_FLOW,
        "name": "waste avocado seeds, fresh, at gate",
        "category": CAT,
        "flowType": "WASTE_FLOW",
    }
    lci_dir = _write_lci(
        tmp_path,
        [
            _ex(
                2,
                is_input=True,
                flow_id=FG_SEED_FLOW,
                flow_name="waste avocado seeds, fresh, at gate",
                provider_id=None,
                amount=1000.0,
                unit="kg",
            ),
        ],
        extra_flows=[seed_flow],
    )
    result, _, _ = imp._inspect_import("127.0.0.1", 1, lci_dir, CAT, _MockClient())
    assert result["ok"] is True, result["errors"]


def test_foreground_waste_output_to_foreground_treatment_process(tmp_path):
    seed_flow = {
        "@context": "http://greendelta.github.io/olca-schema/context.jsonld",
        "@type": "Flow",
        "@id": FG_SEED_FLOW,
        "name": "waste seed residue",
        "category": CAT,
        "flowType": "WASTE_FLOW",
    }
    treat_proc = {
        "@context": "http://greendelta.github.io/olca-schema/context.jsonld",
        "@type": "Process",
        "@id": FG_SEED_TREAT_PROC,
        "name": "foreground seed residue treatment",
        "category": CAT,
        "processType": "UNIT_PROCESS",
        "exchanges": [
            {
                "@type": "Exchange",
                "internalId": 1,
                "isInput": True,
                "isQuantitativeReference": True,
                "amount": 100.0,
                "flow": {
                    "@type": "Flow",
                    "@id": FG_SEED_FLOW,
                    "name": "waste seed residue",
                },
                "unit": {"@type": "Unit", "name": "kg"},
            }
        ],
    }
    lci_dir = _write_lci(
        tmp_path,
        [
            _ex(
                2,
                is_input=False,
                flow_id=FG_SEED_FLOW,
                flow_name="waste seed residue",
                provider_id=FG_SEED_TREAT_PROC,
                provider_name="foreground seed residue treatment",
                amount=100.0,
                unit="kg",
            ),
        ],
        extra_flows=[seed_flow],
        extra_processes=[treat_proc],
    )
    inventory, load_errors = load_lci_inventory(lci_dir)
    assert load_errors == []
    assert _lci_semantic_errors(inventory) == []
    ordered = _sort_inventory_for_import(inventory)
    proc_order = [i["id"] for i in ordered if i["entity_type"] == "Process"]
    # Provider treatment process must be imported before waste-generating process.
    assert proc_order.index(FG_SEED_TREAT_PROC) < proc_order.index(FG_GROSS_PROC)


def test_validate_providers_batch_accepts_waste_treatment_and_rejects_wrong_direction(
    monkeypatch,
):
    client = _MockClient()
    monkeypatch.setattr(ro, "create_ipc_client", lambda host, port: client)
    monkeypatch.setattr(ro, "close_ipc_client", lambda c: None)

    res = ro.validate_providers_batch(
        "127.0.0.1",
        8080,
        [
            {"process_id": LANDFILL_PROC, "flow_id": MSW_FLOW},
            {"process_id": WW_MARKET_PROC, "flow_id": WW_FLOW},
            {"process_id": ELE_MARKET_PROC, "flow_id": ELE_FLOW},
        ],
    )
    assert res["ok"] is True, res["errors"]
    checks = {c["process_id"]: c for c in res["checks"]}
    assert checks[LANDFILL_PROC]["output_flow_match"] is True
    assert checks[LANDFILL_PROC]["provider_direction"] == "input"
    assert checks[LANDFILL_PROC]["provider_unit"]["name"] == "kg"
    assert checks[WW_MARKET_PROC]["output_flow_match"] is True
    assert checks[WW_MARKET_PROC]["provider_unit"]["name"] == "m3"
    assert checks[ELE_MARKET_PROC]["output_flow_match"] is True
    assert checks[ELE_MARKET_PROC]["provider_direction"] == "output"

    bad = ro.validate_providers_batch(
        "127.0.0.1",
        8080,
        [
            {"process_id": CONCRETE_PROC, "flow_id": MSW_FLOW},
            {"process_id": ELE_CONSUMER_PROC, "flow_id": ELE_FLOW},
            {"process_id": LANDFILL_PROC, "flow_id": CO2_FLOW},
            {"process_id": AVOIDED_PROC, "flow_id": ELE_FLOW},
        ],
    )
    assert bad["ok"] is False
    assert len(bad["errors"]) == 4
    assert all(c["output_flow_match"] is False for c in bad["checks"])


# ===========================================================================
# NEGATIVE CASES: wrong-direction & invalid provider links MUST be blocked
# ===========================================================================


@pytest.mark.parametrize(
    "provider_id,provider_name",
    [
        (LANDFILL_PROC, "sanitary landfill"),
        (MSW_MARKET_PROC, "market for municipal solid waste"),
    ],
)
def test_preflight_rejects_waste_flow_as_input_with_provider(
    tmp_path, provider_id, provider_name
):
    """Exact BIO1 bug: WASTE_FLOW with isInput=True + defaultProvider must be rejected."""
    lci_dir = _write_lci(
        tmp_path,
        [
            _ex(
                2,
                is_input=True,
                flow_id=MSW_FLOW,
                flow_name="municipal solid waste",
                provider_id=provider_id,
                provider_name=provider_name,
                amount=924.168,
                unit="kg",
            ),
        ],
    )
    result, _, _ = imp._inspect_import("127.0.0.1", 1, lci_dir, CAT, _MockClient())
    assert result["ok"] is False
    assert any("isInput: false" in err for err in result["errors"]), result["errors"]


def test_preflight_rejects_waste_output_to_non_treatment_provider(tmp_path):
    """Concrete process only outputs MSW (waste generator); cannot treat MSW."""
    lci_dir = _write_lci(
        tmp_path,
        [
            _ex(
                2,
                is_input=False,
                flow_id=MSW_FLOW,
                flow_name="municipal solid waste",
                provider_id=CONCRETE_PROC,
                amount=100.0,
                unit="kg",
            ),
        ],
    )
    result, _, _ = imp._inspect_import("127.0.0.1", 1, lci_dir, CAT, _MockClient())
    assert result["ok"] is False
    assert any("does not accept waste flow" in err for err in result["errors"]), result["errors"]


def test_preflight_rejects_product_output_with_provider(tmp_path):
    """PRODUCT_FLOW with isInput=False + defaultProvider is wrong direction."""
    lci_dir = _write_lci(
        tmp_path,
        [
            _ex(
                2,
                is_input=False,
                flow_id=ELE_FLOW,
                flow_name="electricity, medium voltage",
                provider_id=ELE_CONSUMER_PROC,
                amount=10.0,
                unit="kWh",
            ),
        ],
    )
    result, _, _ = imp._inspect_import("127.0.0.1", 1, lci_dir, CAT, _MockClient())
    assert result["ok"] is False
    assert any("isInput: true" in err for err in result["errors"]), result["errors"]


def test_preflight_rejects_product_input_to_consumer_only_provider(tmp_path):
    """Provider only consumes electricity (is_input=True), does not output it."""
    lci_dir = _write_lci(
        tmp_path,
        [
            _ex(
                2,
                is_input=True,
                flow_id=ELE_FLOW,
                flow_name="electricity, medium voltage",
                provider_id=ELE_CONSUMER_PROC,
                amount=10.0,
                unit="kWh",
            ),
        ],
    )
    result, _, _ = imp._inspect_import("127.0.0.1", 1, lci_dir, CAT, _MockClient())
    assert result["ok"] is False
    assert any("does not output referenced flow" in err for err in result["errors"]), result["errors"]


@pytest.mark.parametrize("is_input", [False, True])
def test_preflight_rejects_elementary_flow_with_provider(tmp_path, is_input):
    lci_dir = _write_lci(
        tmp_path,
        [
            _ex(
                2,
                is_input=is_input,
                flow_id=CO2_FLOW,
                flow_name="Carbon dioxide, fossil",
                provider_id=LANDFILL_PROC,
                amount=128.0,
                unit="kg",
            ),
        ],
    )
    result, _, _ = imp._inspect_import("127.0.0.1", 1, lci_dir, CAT, _MockClient())
    assert result["ok"] is False
    assert any("elementary flow" in err for err in result["errors"]), result["errors"]


def test_preflight_rejects_avoided_product_as_provider(tmp_path):
    lci_dir = _write_lci(
        tmp_path,
        [
            _ex(
                2,
                is_input=True,
                flow_id=ELE_FLOW,
                flow_name="electricity, medium voltage",
                provider_id=AVOIDED_PROC,
                amount=10.0,
                unit="kWh",
            ),
        ],
    )
    result, _, _ = imp._inspect_import("127.0.0.1", 1, lci_dir, CAT, _MockClient())
    assert result["ok"] is False
    assert any("does not output referenced flow" in err for err in result["errors"]), result["errors"]


def test_preflight_rejects_foreground_waste_input_with_default_provider(tmp_path):
    """Exact BIO1 SEED bug: foreground WASTE_FLOW input must not have defaultProvider."""
    seed_flow = {
        "@context": "http://greendelta.github.io/olca-schema/context.jsonld",
        "@type": "Flow",
        "@id": FG_SEED_FLOW,
        "name": "waste avocado seeds",
        "category": CAT,
        "flowType": "WASTE_FLOW",
    }
    seed_proc = {
        "@context": "http://greendelta.github.io/olca-schema/context.jsonld",
        "@type": "Process",
        "@id": FG_SEED_TREAT_PROC,
        "name": "seed supply",
        "category": CAT,
        "processType": "UNIT_PROCESS",
        "exchanges": [
            {
                "@type": "Exchange",
                "internalId": 1,
                "isInput": False,
                "isQuantitativeReference": True,
                "amount": 1000.0,
                "flow": {"@type": "Flow", "@id": FG_SEED_FLOW, "name": "waste avocado seeds"},
                "unit": {"@type": "Unit", "name": "kg"},
            }
        ],
    }
    lci_dir = _write_lci(
        tmp_path,
        [
            _ex(
                2,
                is_input=True,
                flow_id=FG_SEED_FLOW,
                flow_name="waste avocado seeds",
                provider_id=FG_SEED_TREAT_PROC,
                amount=1000.0,
                unit="kg",
            ),
        ],
        extra_flows=[seed_flow],
        extra_processes=[seed_proc],
    )
    result, _, _ = imp._inspect_import("127.0.0.1", 1, lci_dir, CAT, _MockClient())
    assert result["ok"] is False
    assert any("isInput: false" in err for err in result["errors"]), result["errors"]
