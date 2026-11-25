"""Legacy spec binding inference (§3.3) — only module with product spec id literals."""
from __future__ import annotations

from backend.workflow.config import Node

ORCHESTRATE = "harness/specs/orchestrate"
REVIEW_VERDICT = "harness/specs/review-verdict"
EXEC_HANDOFF = "harness/specs/exec-handoff"
FROM_PRODUCES = {"from": "produces"}


def legacy_submit_kind(node: Node, agent: str) -> str | None:
    deliver = node.agents[agent].definition.deliver
    return deliver.submit if deliver else None


def infer_spec_ref(node: Node, agent: str) -> tuple[object | None, bool]:
    """Return (spec_ref, implicit)."""
    if node.is_writer(agent):
        return FROM_PRODUCES, True
    kind = legacy_submit_kind(node, agent)
    if kind == "verdict":
        return REVIEW_VERDICT, True
    if kind == "artifact":
        return ORCHESTRATE, True
    if kind is None:
        return EXEC_HANDOFF, True
    return None, False


def resolve_produces_spec(node: Node) -> str:
    for prod in node.produces:
        if prod.spec:
            return prod.spec
    raise ValueError("no produce spec")


def resolve_spec_ref(node: Node, agent: str, ref: object, *, root) -> str:
    """Map binding ref to repo-relative spec path for load_spec."""
    from backend.workflow.config import ConfigError

    if isinstance(ref, dict) and ref.get("from") == "produces":
        if not node.is_writer(agent):
            ref, _ = infer_spec_ref(node, agent)
            if ref is None:
                raise ConfigError(f"node {node.id} agent {agent}: spec_binding_missing")
            return resolve_spec_ref(node, agent, ref, root=root)
        for prod in node.produces:
            if prod.spec:
                return prod.spec
        kind = legacy_submit_kind(node, agent)
        if kind == "artifact":
            return ORCHESTRATE
        if kind is None:
            return EXEC_HANDOFF
        raise ConfigError(f"node {node.id} agent {agent}: no produce spec")
    if isinstance(ref, str):
        return ref
    raise ConfigError(f"node {node.id} agent {agent}: invalid spec ref {ref!r}")