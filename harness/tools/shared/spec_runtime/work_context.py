"""Build work_context.json for submit MCP + host evaluate (§3.5, §3.8.4)."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from backend.workflow import layout
from backend.workflow.config import Node, load_spec

from harness.tools.shared.spec_runtime.binding import compile_binding, binding_out_edges
from harness.tools.shared.spec_runtime.digest import outputs_digest


def build_work_context(
    root: Path,
    workspace: Path,
    node: Node,
    agent: str,
    *,
    specs: dict[str, Any],
    round_no: int,
    binding_doc: dict[str, Any],
    redo_targets: dict[str, list[str]] | None = None,
    executor_last: dict | None = None,
    entered_from: dict | None = None,
    last_delivery: dict | None = None,
    review: dict | None = None,
    pending_redo: dict | None = None,
) -> dict[str, Any]:
    spec = node.spec_binding(root, agent)
    edges = binding_out_edges(node, agent, spec)
    binding = compile_binding(spec, edges, root=root)
    art = layout.artifacts_root_for_submit(workspace, node)
    produces = []
    if node.is_writer(agent):
        for p in node.produces:
            if not p.spec:
                continue
            sp = specs.get(p.spec) or load_spec(root, p.spec)
            produces.append(
                {
                    "slot": "main",
                    "role": "authority",
                    "path": str(layout.produce_target(workspace, node, p.path)),
                    "spec_id": sp.id,
                    "schema": sp.schema_,
                }
            )
    routes = []
    for e in node.outgoing(agent):
        if e.when:
            routes.append({"when": e.when, "to": e.to, "max": e.max, "used": 0})
    digest = outputs_digest(workspace, node, {p.spec: load_spec(root, p.spec) for p in node.produces if p.spec})
    return {
        "protocol": 3,
        "agent": agent,
        "node_id": node.id,
        "node_rev": getattr(node, "rev", 0) or 0,
        "round": round_no,
        "binding_hash": binding_doc.get("binding_hash") or binding.binding_hash,
        "is_writer": node.is_writer(agent),
        "artifacts_root": str(art),
        "produces": produces,
        "results_area": None,
        "routes": routes,
        "redo_targets": redo_targets or {},
        "entered_from": entered_from,
        "last_delivery": last_delivery,
        "review": review
        or {"status": "pending", "mode": "review", "target_digest": digest, "approved_digest": None},
        "pending_redo": pending_redo,
        "outputs_digest": digest,
        "executor_last": executor_last,
        "artifacts_root_compat": str(art),
        "produces_compat": produces,
    }