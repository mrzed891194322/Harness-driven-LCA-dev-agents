"""Create a foreground from a validated plan in an authorized IPC session.

The caller holds the endpoint guard and supplies a durable journal callback.
Only the freshly created native system may need a category update. Never
retry a write or delete an object when a response is lost.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Callable
from graphlib import TopologicalSorter
from uuid import uuid4

import olca_schema as o

from .category import locked_category, require_new, verify_identity
from .system_links import prepare_system, verify_system
from .system_model import exact, load_model, number, reference
from .timeout_policy import ipc_read_scope, product_system_read_sec


def _require(ok, message):
    if not ok:
        raise ValueError(message)


def _id(ref):
    return getattr(ref, "id", None)


_EXPONENTS = str.maketrans("²³", "23")


def same_unit(left: str, right: str) -> bool:
    """Allow m³/m3 spelling variants only, never convert dimensions or prefixes."""
    return (
        isinstance(left, str)
        and isinstance(right, str)
        and bool(left.strip())
        and left.translate(_EXPONENTS) == right.translate(_EXPONENTS)
    )


def _basis(client, groups, symbol, prop=None):
    """Use actual unit IDs. Never guess between identically named units."""
    matches = []
    group_id = _id(exact(client, o.FlowProperty, prop.id).unit_group) if prop else None
    for group in groups:
        if prop is not None and group.id != group_id:
            continue
        for unit in group.units or []:
            if same_unit(unit.name, symbol) and unit.id:
                matches.append((group, unit))
    matches = [pair for pair in matches if pair[1].name == symbol] or matches
    _require(len(matches) == 1, f"单位不存在或不唯一：{symbol}")
    group, unit = matches[0]
    prop = prop or group.default_flow_property
    if not _id(prop):
        candidates = [
            p.to_ref()
            for p in client.get_all(o.FlowProperty)
            if _id(p.unit_group) == group.id and p.id
        ]
        _require(len(candidates) == 1, f"无法确定单位对应的流属性：{symbol}")
        prop = candidates[0]
    return prop, unit.to_ref()


def _new_process(name, row, basis, category):
    prop, unit = basis
    label = f"{name} | {row['id']} | {row['product']}"
    flow = o.Flow(
        id=str(uuid4()),
        name=label,
        category=category,
        version="01.00.000",
        flow_type=o.FlowType.PRODUCT_FLOW,
        flow_properties=[
            o.FlowPropertyFactor(
                conversion_factor=1,
                flow_property=prop,
                is_ref_flow_property=True,
            )
        ],
    )
    amount = number(row["reference_quantity"])
    _require(amount > 0, "过程参考量必须大于零")
    output = o.Exchange(
        internal_id=1,
        flow=flow.to_ref(),
        unit=unit,
        flow_property=prop,
        amount=amount,
        is_input=False,
        is_quantitative_reference=True,
    )
    process = o.Process(
        id=str(uuid4()),
        name=label,
        category=category,
        version="01.00.000",
        process_type=o.ProcessType.UNIT_PROCESS,
        exchanges=[output],
        last_internal_id=1,
    )
    return flow, process


def _resolve(client, groups, processes, row):
    kind, direction = row["kind"], row["direction"]
    _require(direction in ("input", "output"), "未知交换方向")
    if kind == "elementary":
        flow = exact(client, o.Flow, row["flow_id"])
        props = [
            p.flow_property
            for p in flow.flow_properties or []
            if p.is_ref_flow_property and _id(p.flow_property)
        ]
        _require(
            flow.flow_type == o.FlowType.ELEMENTARY_FLOW
            and len(props) == 1
            and not row.get("provider"),
            "基本流必须具有唯一参考属性且无供方",
        )
        if row.get("compartment"):
            _require(flow.category == row["compartment"], "基本流环境介质不符")
        prop, unit = _basis(client, groups, row["unit"], props[0])
        return None, flow.to_ref(), prop, unit

    if kind == "internal":
        _require(
            direction == "input" and row["provider"] in processes,
            "内部流需要指定前景供方，且仅在消费工序记一次输入",
        )
        source = processes[row["provider"]]
        ref = source.exchanges[0]
    else:
        _require(
            (kind, direction) in (("external", "input"), ("waste", "output")),
            "外购产品应为输入，送处理的废物应为输出",
        )
        source = exact(client, o.Process, row["provider"])
        ref = reference(client, source)
        flow = exact(client, o.Flow, row["flow_id"])
        expected = o.FlowType.WASTE_FLOW if kind == "waste" else o.FlowType.PRODUCT_FLOW
        _require(
            _id(ref.flow) == flow.id
            and flow.flow_type == expected
            and ref.flow.flow_type in (None, expected)
            and bool(ref.is_input) == (kind == "waste")
            and (
                not row.get("process_type")
                or getattr(source.process_type, "value", None) == row["process_type"]
            ),
            f"{row['id']} 的供方参考流、方向或类型不符",
        )
        _require(
            any(
                u.id == _id(ref.unit) and u.name == ref.unit.name
                for group in groups
                for u in group.units or []
                if u.id
            )
            and (
                not flow.flow_properties
                or any(
                    _id(p.flow_property) == _id(ref.flow_property)
                    for p in flow.flow_properties
                )
            ),
            f"{row['id']} 的供方单位或流属性与库中记录不符",
        )
    _require(
        _id(ref.unit)
        and same_unit(ref.unit.name, row["unit"])
        and _id(ref.flow_property),
        f"{row['id']} 数量必须先换算至供应过程的参考单位",
    )
    return source.to_ref(), ref.flow, ref.flow_property, ref.unit


def _prepare(client, plan, category):
    """Resolve every reference and every link before issuing the first write."""
    groups = client.get_all(o.UnitGroup)
    products, processes, parents = {}, {}, {}
    for row in plan["processes"]:
        pid = row["id"]
        _require(pid not in processes, "重复的工序 ID")
        products[pid], processes[pid] = _new_process(
            plan["name"], row, _basis(client, groups, row["unit"]), category
        )
        parents[pid] = set()
    root = plan["reference_process_id"]
    _require(root in processes, "参考工序不存在")
    index = {}
    for row in plan["exchanges"]:
        pid, key = row["process"], row["id"]
        _require(pid in processes and key not in index, "工序不存在或交换 ID 重复")
        amount = number(row["quantity"])
        _require(amount >= 0, "交换量须非负，方向单独指定")
        source, flow, prop, unit = _resolve(client, groups, processes, row)
        if row["kind"] == "internal":
            parents[pid].add(row["provider"])
        process = processes[pid]
        process.last_internal_id += 1
        ex = o.Exchange(
            internal_id=process.last_internal_id,
            flow=flow,
            flow_property=prop,
            unit=unit,
            amount=amount,
            is_input=row["direction"] == "input",
            default_provider=source,
            description=key,
        )
        process.exchanges.append(ex)
        index[key] = (process.id, ex.internal_id)
    # Each consumer must be saved after its suppliers. Cycles require explicit
    # updates and cannot be built safely with create-only writes.
    order = list(TopologicalSorter(parents).static_order())
    reachable = {root}
    for pid in reversed(order):
        if pid in reachable:
            reachable.update(parents[pid])
    _require(len(reachable) == len(processes), "有工序未连接到参考工序")
    return products, processes, order, index


def _event(obj, phase):
    data = dict(
        phase=phase,
        kind=type(obj).__name__,
        id=obj.id,
        name=obj.name,
        category=obj.category,
    )
    if isinstance(obj, o.ProductSystem):
        if not obj.ref_process or not obj.ref_process.id:
            raise ValueError("产品系统缺少参考过程")
        data["reference_process_id"] = obj.ref_process.id
    return data


def _put(client, obj, record):
    require_new(client, obj)
    record(_event(obj, "intent"))
    saved = client.put(obj)
    _require(
        _id(saved) == obj.id, f"{type(obj).__name__} 新增结果不明，请核查，禁止重试"
    )
    record(_event(obj, "created"))


def _readback(client, obj):
    actual = exact(client, type(obj), obj.id)
    verify_identity(obj, actual)
    return actual


def _verify_process(expected, actual):
    rows = {e.internal_id: e for e in actual.exchanges or []}
    _require(
        actual.process_type == o.ProcessType.UNIT_PROCESS
        and len(rows) == len(actual.exchanges or []) == len(expected.exchanges),
        "回读的前景过程类型或交换数不符",
    )
    for e in expected.exchanges:
        a = rows.get(e.internal_id)
        _require(
            a is not None
            and _id(a.flow) == _id(e.flow)
            and _id(a.flow_property) == _id(e.flow_property)
            and _id(a.unit) == _id(e.unit)
            and a.unit.name == e.unit.name
            and bool(a.is_input) == e.is_input
            and bool(a.is_quantitative_reference) == bool(e.is_quantitative_reference)
            and not a.is_avoided_product
            and not a.amount_formula
            and math.isclose(number(a.amount), e.amount, rel_tol=1e-12)
            and _id(a.default_provider) == _id(e.default_provider),
            f"过程 {expected.id} 的交换 {e.internal_id} 回读验证失败",
        )
    return rows


def build(client, endpoint: str, plan: dict, record: Callable) -> dict:
    """Persist and read back one new foreground and its linked product system."""
    category = locked_category()
    flows, processes, order, index = _prepare(client, plan, category)
    root = processes[plan["reference_process_id"]]
    ref = root.exchanges[0]
    prepared = prepare_system(
        client,
        root,
        ref,
        category,
        processes=processes.values(),
        flows=flows.values(),
        allow_server_linking=True,
    )
    if prepared is not None and not prepared.id:
        raise ValueError("产品系统缺少 UUID")
    for pid in order:
        _put(client, flows[pid], record)
        flow = _readback(client, flows[pid])
        props = flow.flow_properties or []
        _require(
            flow.flow_type == o.FlowType.PRODUCT_FLOW
            and len(props) == 1
            and props[0].is_ref_flow_property
            and props[0].conversion_factor == 1
            and _id(props[0].flow_property)
            == _id(flows[pid].flow_properties[0].flow_property),
            "新建产品流回读不符",
        )
        record(_event(flow, "verified"))
        process = processes[pid]
        _put(client, process, record)
        _verify_process(process, _readback(client, process))
        record(_event(process, "verified"))

    if prepared is not None:
        sid = prepared.id
        with ipc_read_scope(product_system_read_sec()):
            _put(client, prepared, record)
        system, current_root, unit, prop, info = load_model(client, endpoint, sid)
        verify_system(prepared, system)
    else:
        config = o.LinkingConfig(
            prefer_unit_processes=True,
            provider_linking=o.ProviderLinking.PREFER_DEFAULTS,
        )
        base_event = dict(
            kind="ProductSystem",
            name=root.name,
            category=category,
            reference_process_id=root.id,
        )
        record(dict(phase="intent", id=None, **base_event))
        with ipc_read_scope(product_system_read_sec()):
            sid = client.create_categorized_product_system(
                root,
                config,
                category,
                record=lambda event: record({**event, **base_event}),
            )
        if not isinstance(sid, str) or not sid:
            raise ValueError("产品系统创建结果不明，请核查，禁止重试")
        system, current_root, unit, prop, info = load_model(client, endpoint, sid)
        _require(
            system.id == sid
            and system.name == root.name
            and system.category == category
            and system.ref_process is not None
            and system.ref_process.id == root.id
            and system.ref_exchange is not None
            and system.ref_exchange.internal_id == ref.internal_id
            and len(system.processes or []) >= len(processes)
            and bool(system.process_links),
            "系统回读的过程、分类、供方连接或计量基准不符。",
        )
    _require(
        info["graph"]["status"] == "success"
        and info["reference_process_id"] == root.id
        and info["reference_exchange_id"] == ref.internal_id
        and info["reference_flow_id"] == ref.flow.id
        and unit.id == ref.unit.id
        and unit.name == ref.unit.name
        and prop.id == ref.flow_property.id
        and math.isclose(number(system.target_amount), ref.amount, rel_tol=1e-12),
        "产品系统图、参考过程或目标量与计划不符",
    )
    # Verify final amounts on each process, even if the aggregate did not change.
    saved = {}
    for process in processes.values():
        actual_process = (
            current_root
            if process.id == root.id
            else exact(client, o.Process, process.id)
        )
        verify_identity(process, actual_process)
        saved[process.id] = _verify_process(process, actual_process)
    expected = Counter(
        (pid, n, ex.flow.id, ex.default_provider.id)
        for pid, rows in saved.items()
        for n, ex in rows.items()
        if ex.default_provider
    )
    actual = Counter(
        (
            link.process.id,
            getattr(link.exchange, "internal_id", None),
            _id(link.flow),
            _id(link.provider),
        )
        for link in system.process_links or []
        if _id(link.process) in saved
    )
    _require(actual == expected, "系统实际连接与工序交换或供方不一致")
    record(_event(system, "verified"))
    exchanges = []
    for key, (pid, n) in index.items():
        ex = saved[pid][n]
        exchanges.append(
            dict(
                id=key,
                process_id=pid,
                exchange_id=n,
                flow_id=ex.flow.id,
                provider_id=_id(ex.default_provider),
                quantity=ex.amount,
                unit=ex.unit.name,
                direction="input" if ex.is_input else "output",
            )
        )
    return dict(
        product_system_id=sid,
        reference_process_id=root.id,
        process_ids={k: p.id for k, p in processes.items()},
        exchanges=exchanges,
        graph=info["graph"],
        target_amount=system.target_amount,
        target_unit=unit.name,
    )
