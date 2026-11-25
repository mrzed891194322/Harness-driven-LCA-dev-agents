"""Build work_context.json for submit MCP + host evaluate (§3.5, §3.8.4)."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from backend.workflow import layout
from backend.workflow.config import Node, load_spec

from harness.tools.shared.spec_runtime.binding import compile_binding, binding_out_edges
from harness.tools.shared.spec_runtime.digest import outputs_digest


def _load_result_schema_dict(root: Path, spec) -> dict[str, Any] | None:
    if spec.form != "results":
        return None
    result = spec.result
    if not isinstance(result, dict):
        return None
    rel = result.get("schema")
    if not rel or not spec.path:
        return None
    path = root / spec.path / str(rel)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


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
    results_area = None
    if spec.form == "results":
        results_area = str(layout.results_area_dir(workspace, node.id, agent, node))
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
    forbidden_paths = [
        {"path": str(layout.produce_target(workspace, node, p.path))} for p in node.produces if p.path
    ]
    result_schema = _load_result_schema_dict(root, spec)
    routes = []
    for e in node.outgoing(agent):
        if e.when:
            routes.append({"when": e.when, "to": e.to, "max": e.max, "used": 0})
    digest = outputs_digest(workspace, node, {p.spec: load_spec(root, p.spec) for p in node.produces if p.spec})
    review_targets = [key for key in node.agents if (node.spec_binding(root, key).on_enter or {}).get("review_target")]
    return {
        "protocol": 3,
        "workspace": str(workspace),
        "node_produces": [p.model_dump() for p in node.produces],
        "node_has_review_target": bool(review_targets),
        "review_target_agents": review_targets,
        "agent": agent,
        "node_id": node.id,
        "node_rev": getattr(node, "rev", 0) or 0,
        "round": round_no,
        "binding_hash": binding_doc.get("binding_hash") or binding.binding_hash,
        "is_writer": node.is_writer(agent),
        "artifacts_root": str(art),
        "produces": produces,
        "forbidden_paths": forbidden_paths,
        "results_area": results_area,
        "result_schema": result_schema,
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