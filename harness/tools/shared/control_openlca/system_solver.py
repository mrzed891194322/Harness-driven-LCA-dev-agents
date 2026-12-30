"""Read-only product system calculation and single-parameter comparisons."""

from __future__ import annotations

import math
from contextlib import contextmanager
from typing import Literal

import olca_schema as o
from pydantic import BaseModel, ConfigDict, Field, FiniteFloat

from .connection import build_endpoint, close_ipc_client, create_ipc_client
from .guard import cleanup_budget
from .lci_inventory import utc_now
from .system_model import baseline_overrides, exact, load_model, number, parameters
from .system_receipts import directory, save


class FlowTarget(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    flow_id: str = Field(min_length=1)
    direction: Literal["input", "output"]
    location_id: str | None


class Perturbation(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    name: str = Field(min_length=1)
    context_id: str | None = None
    baseline: FiniteFloat
    low: FiniteFloat
    high: FiniteFloat


def _checked_parameter(client, system, p: Perturbation):
    if not p.low < p.baseline < p.high:
        raise ValueError("Require low < baseline < high")
    options = [x for x in parameters(client, system, p.context_id) if x.name == p.name]
    if len(options) != 1:
        raise ValueError("Parameter must exist uniquely in the selected context")
    param = (
        options[0]
        if p.context_id is not None
        else exact(client, o.Parameter, options[0].id)
    )
    expected = (
        o.ParameterScope.PROCESS_SCOPE
        if p.context_id is not None
        else o.ParameterScope.GLOBAL_SCOPE
    )
    if (
        param.name != p.name
        or param.is_input_parameter is not True
        or param.parameter_scope not in (None, expected)
    ):
        raise ValueError("Only input parameters in the selected scope may vary")
    matching = [
        v
        for v in baseline_overrides(system)
        if v.name == p.name and getattr(v.context, "id", None) == p.context_id
    ]
    if len(matching) > 1 or (matching and matching[0].is_protected):
        raise ValueError("Ambiguous or protected baseline parameter")
    base = matching[0] if matching else param
    if not math.isclose(number(base.value), p.baseline, rel_tol=1e-12):
        raise ValueError("Parameter baseline differs from the active model")


@contextmanager
def _result(client, setup):
    # Keep the handle even if waiting fails, and never issue a successful
    # evidence record before disposal of all baseline/scenario handles.
    result = client.calculate(setup)
    try:
        state = result.wait_until_ready()
        if state.error or state.is_ready is not True:
            raise RuntimeError(state.error or "openLCA result is not ready")
        yield result
    finally:
        with cleanup_budget():
            result.dispose()


def _totals(result, with_method):
    rows = {}
    for value in result.get_total_flows():
        env = value.envi_flow
        if not env or not env.flow or not env.flow.id or type(env.is_input) is not bool:
            raise ValueError("Incomplete elementary flow or direction")
        direction = "input" if env.is_input else "output"
        loc = getattr(env.location, "id", None)
        key = ("inventory", env.flow.id, direction, loc)
        if (env.location and not loc) or key in rows:
            raise ValueError("Ambiguous environmental flow key")
        rows[key] = (
            dict(
                flow_id=env.flow.id,
                name=env.flow.name,
                compartment=env.flow.category,
                direction=direction,
                location_id=loc,
                unit=env.flow.ref_unit,
                quantity=number(value.amount),
            ),
            env,
        )
    if not rows:
        raise ValueError("No life cycle inventory was returned")
    if with_method:
        impacts = result.get_total_impacts()
        if not impacts:
            raise ValueError("No LCIA results were returned for the method")
        for value in impacts:
            impact = value.impact_category
            if not impact or not impact.id:
                raise ValueError("Incomplete impact result")
            key = ("impact", impact.id, None, None)
            if key in rows:
                raise ValueError("Duplicate impact category")
            rows[key] = (
                dict(
                    impact_id=impact.id,
                    name=impact.name,
                    unit=impact.ref_unit,
                    quantity=number(value.amount),
                ),
                impact,
            )
    return rows


def _targets(rows, flows, impacts):
    keys = []
    for target in flows:
        if isinstance(target, str):
            matches = [k for k in rows if k[:2] == ("inventory", target)]
            if len(matches) != 1:
                raise ValueError(
                    "Missing or ambiguous target. Specify flow_id, direction and location_id."
                )
            keys.append(matches[0])
        else:
            t = FlowTarget.model_validate(target)
            keys.append(("inventory", t.flow_id, t.direction, t.location_id))
    keys.extend(("impact", uid, None, None) for uid in impacts)
    if len(set(keys)) != len(keys) or any(k not in rows for k in keys):
        raise ValueError("Repeated or absent contribution target")
    return keys


def _metric(key, row):
    kind, uid, direction, location_id = key
    return dict(
        kind=kind,
        target_id=uid,
        direction=direction,
        location_id=location_id,
        unit=row["unit"],
    )


def _direct(result, rows, targets):
    contributions, checks = [], []
    for k in targets:
        row, ref = rows[k]
        metric = _metric(k, row)
        values = (
            result.get_flow_contributions_of(ref)
            if k[0] == "inventory"
            else result.get_impact_contributions_of(ref)
        )
        if not values:
            raise ValueError("No process contributions were returned")
        entries, seen = [], set()
        for value in values:
            tf = value.tech_flow
            process = getattr(tf, "provider", None)
            flow_id = getattr(getattr(tf, "flow", None), "id", None)
            if (
                not process
                or not process.id
                or not flow_id
                or (process.id, flow_id) in seen
            ):
                raise ValueError(
                    "Missing or duplicate provider and technical flow pair"
                )
            seen.add((process.id, flow_id))
            amount = number(value.amount)
            if amount != 0:
                entries.append(
                    dict(
                        **metric,
                        process_id=process.id,
                        flow_id=flow_id,
                        name=process.name,
                        quantity=amount,
                        provider_type=getattr(process.ref_type, "value", None),
                    )
                )
        total = math.fsum(e["quantity"] for e in entries)
        residual = row["quantity"] - total
        scale = math.fsum(abs(e["quantity"]) for e in entries)
        if not math.isfinite(residual) or abs(residual) > 1e-8 * scale:
            raise ValueError(
                "Direct contributions do not reconcile with the reported total"
            )
        checks.append(
            dict(
                **metric,
                quantity=row["quantity"],
                summed=total,
                residual=residual,
                count=len(entries),
                omitted_zero_rows=len(values) - len(entries),
            )
        )
        contributions.extend(sorted(entries, key=lambda e: -abs(e["quantity"])))
    return contributions, checks


def solve_system(
    host: str,
    port: int,
    product_system_id: str,
    amount: float,
    impact_method_id: str | None = None,
    flow_ids: list[str | FlowTarget] | None = None,
    impact_ids: list[str] | None = None,
    parameter: Perturbation | None = None,
    *,
    receipt_folder=None,
) -> dict:
    folder = directory() if receipt_folder is None else receipt_folder
    started = utc_now()
    amount = number(amount)
    if amount <= 0:
        raise ValueError("Provide a positive amount in the product system target unit")
    flows, impacts = flow_ids or [], impact_ids or []
    if len(flows) + len(impacts) > 10:
        raise ValueError("Select up to ten contribution targets per call")
    if impacts and not impact_method_id:
        raise ValueError("Impact targets need an impact method")
    if parameter is not None:
        parameter = Perturbation.model_validate(parameter)
        if not (flows or impacts):
            raise ValueError(
                "Select environmental flows or impact categories for sensitivity analysis"
            )
    client = create_ipc_client(host, port)
    try:
        system, _, unit, prop, info = load_model(
            client, build_endpoint(host, port), product_system_id
        )
        if info["graph"]["status"] != "success":
            raise ValueError("Resolve product system graph issues before calculation")
        method = (
            exact(client, o.ImpactMethod, impact_method_id)
            if impact_method_id is not None
            else None
        )
        if method and not set(impacts).issubset(
            {i.id for i in method.impact_categories or []}
        ):
            raise ValueError("Selected category does not belong to the impact method")
        if parameter:
            _checked_parameter(client, system, parameter)
        runs = []

        def setup(case):
            params = baseline_overrides(system)
            if parameter:
                params = [
                    v
                    for v in params
                    if not (
                        v.name == parameter.name
                        and getattr(v.context, "id", None) == parameter.context_id
                    )
                ]
                context = (
                    o.Ref(id=parameter.context_id, ref_type=o.RefType.Process)
                    if parameter.context_id is not None
                    else None
                )
                params.append(
                    o.ParameterRedef(
                        context=context,
                        name=parameter.name,
                        value=getattr(parameter, case),
                    )
                )
            setting = o.CalculationSetup(
                target=system.to_ref(),
                amount=amount,
                unit=unit,
                flow_property=prop,
                impact_method=method.to_ref() if method else None,
                parameters=params or None,
            )
            runs.append(
                {"case": case, "setup": setting.to_dict(), "started_at": utc_now()}
            )
            return setting

        with _result(client, setup("baseline")) as result:
            baseline = _totals(result, method is not None)
            targets = _targets(baseline, flows, impacts)
            contributions, checks = _direct(result, baseline, targets)
        runs[-1]["ended_at"] = utc_now()
        scenarios = []
        if parameter:
            compared = {
                k: dict(
                    **_metric(k, baseline[k][0]), baseline=baseline[k][0]["quantity"]
                )
                for k in targets
            }
            for case in ("low", "high"):
                with _result(client, setup(case)) as result:
                    rows = _totals(result, method is not None)
                    for k, entry in compared.items():
                        if (
                            k not in rows
                            or not entry["unit"]
                            or entry["unit"] != rows[k][0]["unit"]
                        ):
                            raise ValueError(
                                "Missing target or inconsistent units across scenarios"
                            )
                        entry[case] = rows[k][0]["quantity"]
                runs[-1]["ended_at"] = utc_now()
            for entry in compared.values():
                entry["observed_change"] = not (
                    entry["low"] == entry["high"] == entry["baseline"]
                )
                scenarios.append(entry)
        return save(
            folder,
            dict(
                operation="solve_system",
                **info,
                amount=amount,
                started_at=started,
                ended_at=utc_now(),
                impact_method_id=impact_method_id,
                impact_method_name=method.name if method else None,
                impact_method_version=method.version if method else None,
                inventory=[
                    row for k, (row, _) in baseline.items() if k[0] == "inventory"
                ],
                impacts=[row for k, (row, _) in baseline.items() if k[0] == "impact"],
                contributions=contributions,
                contribution_checks=checks,
                scenarios=scenarios,
                parameter=parameter.model_dump() if parameter else None,
                runs=runs,
                resource_released=True,
            ),
        )
    finally:
        close_ipc_client(client)
