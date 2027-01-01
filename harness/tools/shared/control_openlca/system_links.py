"""Prepare a complete, categorized ProductSystem before making any write.

The openLCA data/create/system RPC inserts ProductSystem.of(process) without
a category, then auto-completes it. Use only read RPCs until the complete
graph can be sent as a single data/put. Never accept a partial supply chain.
"""

from __future__ import annotations

from collections import Counter, deque
from time import monotonic
from uuid import uuid4

import olca_schema as o

from .category import locked_category, verify_identity
from .readonly import _flow_type_name, _is_provider_exchange
from .timeout_policy import ipc_read_cap_scope, product_system_read_sec


def _candidate(client, flow, prefer_units):
    """Prefer a process of the requested type only when unambiguous."""
    choices = {
        pair.provider.id: pair.provider
        for pair in client.get_providers(flow)
        if pair.flow and pair.flow.id == flow.id and pair.provider and pair.provider.id
    }
    preferred = o.ProcessType.UNIT_PROCESS if prefer_units else o.ProcessType.LCI_RESULT
    refs = list(choices.values())
    if refs and all(r.process_type for r in refs):
        refs = [r for r in refs if r.process_type == preferred] or refs
    if len(refs) != 1:
        raise ValueError(f"流 {flow.id} 无唯一供方，请核实默认供方。")
    return refs[0]


def prepare_system(
    client,
    root,
    ref,
    category,
    *,
    processes=(),
    flows=(),
    prefer_units=True,
    allow_server_linking=False,
):
    """Traverse by process ID, including cycles, retaining only refs and links."""
    category = locked_category(category)
    deadline = monotonic() + product_system_read_sec()
    can_server_link = allow_server_linking and callable(
        getattr(client, "create_categorized_product_system", None)
    )
    needs_server_linking = False

    def remaining():
        seconds = deadline - monotonic()
        if seconds <= 0:
            raise ValueError("产品系统连线预检超时，未提交系统。")
        return seconds

    local = {p.id: p for p in processes}
    local[root.id] = root
    types = {f.id: _flow_type_name(f) for f in flows}
    nodes = {root.id: root.to_ref()}
    pending = deque([root.id])
    links = []
    providers = {}
    supplied = set()
    while pending:
        pid = pending.popleft()
        is_foreground = pid in local
        with ipc_read_cap_scope(remaining()):
            process = local.get(pid) or client.get(o.Process, pid)
        if not process or process.id != pid:
            raise ValueError(f"供方过程 {pid} 不存在，无法完整连线。")
        nodes[pid] = process.to_ref()
        seen = set()
        for ex in process.exchanges or []:
            flow = ex.flow
            if not flow or not flow.id:
                raise ValueError(f"过程 {pid} 交换缺少流。")
            kind = _flow_type_name(flow) or types.get(flow.id)
            if not kind:
                with ipc_read_cap_scope(remaining()):
                    kind = _flow_type_name(client.get(o.Flow, flow.id))
            if not kind or types.setdefault(flow.id, kind) != kind:
                raise ValueError(f"无法核实流 {flow.id} 的类型。")
            if kind == "ELEMENTARY_FLOW":
                continue
            if kind not in ("PRODUCT_FLOW", "WASTE_FLOW"):
                raise ValueError(f"未知流类型 {kind}")
            if _is_provider_exchange(ex, kind):
                supplied.add((pid, flow.id))
                continue
            if bool(ex.is_input) != (kind == "PRODUCT_FLOW"):
                raise ValueError(f"过程 {pid} 交换方向与流类型不符。")
            if ex.internal_id is None or ex.internal_id in seen:
                raise ValueError(f"过程 {pid} 交换内部编号缺失或重复。")
            seen.add(ex.internal_id)
            if not is_foreground and can_server_link:
                needs_server_linking = True
                continue
            provider = ex.default_provider
            if not provider:
                if flow.id not in providers:
                    with ipc_read_cap_scope(remaining()):
                        providers[flow.id] = _candidate(client, flow, prefer_units)
                provider = providers[flow.id]
            if not provider.id or provider.ref_type not in (None, o.RefType.Process):
                raise ValueError(f"流 {flow.id} 的供方不是可核实的过程。")
            if provider.id not in nodes:
                nodes[provider.id] = provider
                pending.append(provider.id)
            links.append(
                o.ProcessLink(
                    process=nodes[pid],
                    provider=provider,
                    exchange=o.ExchangeRef(internal_id=ex.internal_id),
                    flow=flow,
                )
            )
    for link in links:
        if (link.provider.id, link.flow.id) not in supplied:
            raise ValueError(f"供方 {link.provider.id} 与流 {link.flow.id} 不符。")
    remaining()
    if needs_server_linking:
        return None
    return o.ProductSystem(
        id=str(uuid4()),
        version="01.00.000",
        name=root.name,
        category=category,
        ref_process=root.to_ref(),
        ref_exchange=o.ExchangeRef(internal_id=ref.internal_id),
        target_amount=ref.amount,
        target_unit=ref.unit,
        target_flow_property=ref.flow_property,
        processes=list(nodes.values()),
        process_links=links,
    )


def verify_system(expected, actual):
    """Compare all edges by exchange ID, including repeated flows and upstream links."""
    verify_identity(expected, actual)

    def links(system):
        return Counter(
            (link.process.id, link.exchange.internal_id, link.flow.id, link.provider.id)
            for link in system.process_links or []
        )

    if (
        not actual.ref_exchange
        or actual.ref_exchange.internal_id is None
        or actual.ref_exchange.internal_id != expected.ref_exchange.internal_id
    ):
        raise ValueError("ProductSystem ref_exchange is missing or invalid")
    if (
        not actual.ref_process
        or actual.ref_process.id != expected.ref_process.id
        or Counter(p.id for p in actual.processes or [])
        != Counter(p.id for p in expected.processes)
        or links(actual) != links(expected)
        or actual.target_amount != expected.target_amount
        or getattr(actual.target_unit, "id", None)
        != getattr(expected.target_unit, "id", None)
        or getattr(actual.target_flow_property, "id", None)
        != getattr(expected.target_flow_property, "id", None)
    ):
        raise ValueError("系统回读的过程、供方连接或计量基准不符。")
