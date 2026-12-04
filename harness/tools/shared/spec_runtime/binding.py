"""compile_binding pure function (§3.5)."""
from __future__ import annotations

import copy
import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TYPE_CHECKING

if TYPE_CHECKING:
    from backend.workflow.config import Node as _Node
else:
    _Node = object

from backend.workflow.config import Spec
_LEGACY_WRITER = Path(__file__).with_name("legacy_writer_submit.json")


@dataclass
class SpecBinding:
    spec: Spec
    spec_ref: str | dict[str, Any]
    route_field: str
    tool_name: str = "submit"
    tool_description: str = ""
    input_schema: dict[str, Any] = field(default_factory=dict)
    outcomes: dict[str, dict[str, Any]] = field(default_factory=dict)
    binding_hash: str = ""
    review_target: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "protocol": 3,
            "spec": {
                "id": self.spec.id,
                "version": self.spec.version,
                "path": self.spec.path,
                "form": self.spec.form,
                "review_target": self.review_target,
            },
            "tool": {
                "name": self.tool_name,
                "description": self.tool_description,
                "input_schema": self.input_schema,
            },
            "route_field": self.route_field,
            "outcomes": self.outcomes,
            "binding_hash": self.binding_hash,
        }


def _canonical(data: object) -> str:
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _binding_hash(body: dict[str, Any]) -> str:
    return hashlib.sha256(_canonical(body).encode("utf-8")).hexdigest()


def _pattern_meta(meta: dict[str, Any]) -> re.Pattern[str] | None:
    pattern = meta.get("pattern")
    if isinstance(pattern, str) and pattern.strip():
        return re.compile(pattern)
    return None


def _claim_extra_outcomes(
    outcomes_raw: dict[str, dict[str, Any]],
    enabled: set[str],
    compiled: dict[str, dict[str, Any]],
) -> None:
    """Attach pattern-only outcomes to flow ``when`` values not already claimed (e.g. assign_searcher)."""
    patterns: list[tuple[str, re.Pattern[str], dict[str, Any]]] = []
    for name, meta in outcomes_raw.items():
        if not isinstance(meta, dict):
            continue
        rx = _pattern_meta(meta)
        if rx is None:
            continue
        patterns.append((name, rx, meta))
    for edge in sorted(enabled):
        if edge in compiled:
            continue
        for _name, rx, meta in patterns:
            if rx.fullmatch(edge):
                compiled[edge] = copy.deepcopy(meta)
                break


def _legacy_writer_overlay(spec: Spec) -> dict[str, Any]:
    if spec.format != "legacy" or spec.form != "workspace":
        return {}
    if spec.submit:
        return {}
    raw = json.loads(_LEGACY_WRITER.read_text(encoding="utf-8"))
    return raw


def compile_binding(
    spec: Spec,
    out_edges: list[str],
    *,
    root: Path | None = None,
    targets_on_enter: bool | None = None,
    node_ctx: dict[str, Any] | None = None,
) -> SpecBinding:
    """Intersect enabled outcomes with flow edges; emit flat submit schema."""
    _ = node_ctx
    submit = dict(spec.submit or {})
    overlay = _legacy_writer_overlay(spec)
    if overlay:
        submit = {**overlay, **submit}
    route_field = str(submit.get("route_field") or "status")
    outcomes_raw = dict(submit.get("outcomes") or {})
    enabled = {w for w in out_edges if w}
    compiled_outcomes: dict[str, dict[str, Any]] = {}
    for name, meta in outcomes_raw.items():
        if not isinstance(meta, dict):
            continue
        if name in enabled:
            compiled_outcomes[name] = copy.deepcopy(meta)
    _claim_extra_outcomes(outcomes_raw, enabled, compiled_outcomes)
    template_path = submit.get("template")
    properties: dict[str, Any] = {}
    if template_path and spec.path and root is not None:
        tpath = root / spec.path / str(template_path)
        if tpath.is_file():
            tpl = json.loads(tpath.read_text(encoding="utf-8"))
            properties = dict(tpl.get("properties") or {})
    elif overlay.get("template_properties"):
        properties = dict(overlay["template_properties"])

    route_enum = sorted(compiled_outcomes.keys())
    if route_enum:
        properties[route_field] = {"type": "string", "enum": route_enum}
    input_schema = {
        "type": "object",
        "additionalProperties": False,
        "properties": properties,
        "required": [route_field] if route_enum else [],
    }
    review_target = bool((getattr(spec, "on_enter", None) or {}).get("review_target"))
    if targets_on_enter is not None:
        review_target = targets_on_enter

    binding = SpecBinding(
        spec=spec,
        spec_ref=spec.path or spec.id,
        route_field=route_field,
        input_schema=input_schema,
        outcomes=compiled_outcomes,
        review_target=review_target,
    )
    body = {
        "route_field": binding.route_field,
        "outcomes": binding.outcomes,
        "input_schema": binding.input_schema,
        "spec_id": spec.id,
    }
    binding.binding_hash = _binding_hash(body)
    return binding


def submit_route_description(binding: SpecBinding) -> str:
    """Model-facing submit description: per-route required/optional fields (not part of binding_hash)."""
    route = binding.route_field
    legacy = binding.spec.format == "legacy"
    lines = [f"submit：按 {route} 取值只填该路由的字段；未列出的字段会被忽略。"]
    for name in sorted(binding.outcomes):
        meta = binding.outcomes[name] if isinstance(binding.outcomes[name], dict) else {}
        required = list(meta.get("required") or [])
        optional = list(meta.get("optional") or [])
        mins: dict[str, int] = {}
        if (meta.get("escape") or legacy) and "reason" in required:
            mins["reason"] = 20
        if meta.get("redo_request"):
            mins.update(evidence=20, requested_change=10)
        req = ", ".join(f"{k}(≥{mins[k]}字)" if k in mins else k for k in required)
        if meta.get("review") == "reject" and "issues" in required:
            req = req.replace("issues", "issues([{where, problem, expected}])")
        parts = [f"必填 {req}" if req else "无必填"]
        if optional:
            parts.append(f"可选 {', '.join(optional)}")
        lines.append(f"- {route}={name}：{'；'.join(parts)}")
    return "\n".join(lines)


ALL_ARTIFACT_OUTCOMES = ["done", "blocked", "redo_upstream", "assign_executor", "assign_reviewer"]
ALL_VERDICT_OUTCOMES = ["approve", "reject", "approve_redo_upstream", "terminate"]
ALL_HANDOFF_OUTCOMES = ["done", "blocked"]


def binding_out_edges(node: _Node, agent: str, spec: Spec) -> list[str]:
    edges = [e.when for e in node.outgoing(agent) if e.when]
    if edges:
        return edges
    sid = spec.id
    if sid == "orchestrate":
        return list(ALL_ARTIFACT_OUTCOMES)
    if sid == "review-verdict":
        return list(ALL_VERDICT_OUTCOMES)
    if sid == "exec-handoff":
        return list(ALL_HANDOFF_OUTCOMES)
    return edges


def binding_document(root: Path, node: _Node, agent: str) -> dict[str, Any]:
    """Normalized spec_binding.json body (matches snapshot_prompts)."""
    spec = node.spec_binding(root, agent)
    edges = binding_out_edges(node, agent, spec)
    binding = compile_binding(spec, edges, root=root)
    doc = binding.to_dict()
    doc["agent"] = agent
    doc["node_id"] = node.id
    if not doc["tool"].get("description"):
        doc["tool"]["description"] = submit_route_description(binding)
    return doc