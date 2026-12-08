"""Effective read/write scope for one agent: defaults + agent template access + node override + host locks.

Host locks (cannot be changed by any configuration):
  1. the plan (workspace/artifacts/plan/**) is always readable and never writable;
  2. writes only to the node's own runs dir and the artifacts subdirs of its ``produces``
     (revise-lca: existing originals / other revs there are write-denied, I-45);
  3. openLCA writes only inside ``OPENLCA_PROJECT_CATEGORY`` (enforced in control_openlca).

The result feeds pi-runtime's PathGuard (tool_call interception) as glob lists; nothing here
goes into the prompt.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from backend.workflow import layout
from backend.workflow.config import Access, Node

# toggleable read areas (default on); locked areas are not listed here
READ_TOGGLES = ("knowledge", "artifacts")
# toggleable write areas (default off); ``produces`` grants node ``produces`` dirs + full runs dir
WRITE_TOGGLES = ("produces",)
LOCKED = ("plan_readable", "write_only_produces", "openlca_project_category")


@dataclass(frozen=True)
class Scope:
    read_globs: list[str]
    write_globs: list[str]
    denied_write_globs: list[str]
    toggles: dict[str, bool] = field(default_factory=dict)
    locked: tuple[str, ...] = LOCKED
    denied_read_globs: list[str] = field(default_factory=list)
    result_read_grants: list[str] = field(default_factory=list)


def produce_dir(path: str) -> str:
    """Artifacts subdir that a produce entry grants (``bom/bom.json`` -> ``bom``)."""
    first = Path(path).parts[0] if Path(path).parts else ""
    if not first or first in ("..", ".") or first == "plan":
        raise ValueError(f"invalid produces path {path!r}")
    return first


def merge_toggles(*layers: Access) -> dict[str, bool]:
    toggles = {name: True for name in READ_TOGGLES}
    for layer in layers:
        for key, value in layer.read.items():
            if key in toggles:
                toggles[key] = bool(value)
    return toggles


def merge_write_toggles(*layers: Access) -> dict[str, bool]:
    toggles = {name: False for name in WRITE_TOGGLES}
    for layer in layers:
        for key, value in layer.write.items():
            if key in toggles:
                toggles[key] = bool(value)
    return toggles


def produces_write_enabled(node: Node, agent_key: str) -> bool:
    """True when merged ``access.write.produces`` allows writing deliverable dirs (PathGuard + tools)."""
    agent = node.agents[agent_key]
    return merge_write_toggles(agent.definition.access, agent.access)["produces"]


def node_uses_run_checklist(root: Path, node: Node) -> bool:
    """True when a produce spec declares a host check with ``checklist_from_run``."""
    from backend.workflow.config import load_spec

    seen: set[str] = set()
    for prod in node.produces:
        sid = prod.spec
        if not sid or sid in seen:
            continue
        seen.add(sid)
        for check in load_spec(root, sid).checks:
            if check.get("checklist_from_run"):
                return True
    return False


def _is_results_consumer(root: Path, node: Node, agent: str) -> bool:
    from harness.tools.shared.spec_runtime.binding import binding_out_edges, compile_binding

    for edge in node.flow.edges:
        if edge.to != agent or edge.from_ not in node.agents:
            continue
        spec = node.spec_binding(root, edge.from_)
        if spec.form == "results":
            binding = compile_binding(spec, binding_out_edges(node, edge.from_, spec), root=root)
            if binding.outcomes.get(edge.when, {}).get("delivers"):
                return True
    return False


def compute_scope(root: Path, node: Node, agent_key: str, agent_access: Access, workspace: Path | None = None) -> Scope:
    ws = workspace or (root / layout.WORKSPACE)
    art = ws / "artifacts"
    agent = node.agents[agent_key]
    toggles = merge_toggles(agent_access, agent.access)
    try:
        bound_form = node.spec_binding(root, agent_key).form
    except Exception:  # noqa: BLE001
        bound_form = "workspace"

    bom_extract = layout.node_uses_run_deliverables(node)
    read = {
        str(art / "plan") + "/**",  # lock 1
        str(layout.node_dir(ws, node.run_key)) + "/**",
        str(root / layout.TOOLS_SKILLS) + "/**",
    }
    if node_uses_run_checklist(root, node):
        read.add(str(layout.node_checklist_path(ws, node.run_key)))
    if bom_extract:
        read.add(layout.node_feedback_read_glob(ws, node))
    # Path-style tools.skills (repo-root-relative): grant the skill file/dir itself.
    # Claude plugins also contribute SKILL.md paths under harness/tools/plugins/.
    skill_entries = list(agent.tools.skills)
    if getattr(agent.tools, "plugins", None):
        from harness.tools.claude_plugin import resolve_plugins

        for plugin in resolve_plugins(root, list(agent.tools.plugins)):
            skill_entries.extend(plugin.skill_paths)
            read.add(str(plugin.root) + "/**")
    for skill in skill_entries:
        raw = (skill or "").strip()
        if not raw or ("/" not in raw and not raw.startswith(".")):
            continue
        rel = Path(raw)
        if rel.name == "SKILL.md":
            read.add(str(root / rel))
            read.add(str(root / rel.parent) + "/**")
        else:
            read.add(str(root / rel) + "/**")
    for base in layout.spec_dirs():  # product + .benchmark specs (read grant, not name lookup)
        read.add(str(root / base) + "/**")
    for req in node.requires:
        read.add(str(art / req))
        read.add(str(art / req) + "/**")
    for prod in node.produces:
        read.add(layout.produce_write_glob(ws, node, prod.path))
    if toggles["knowledge"]:
        if bom_extract:
            read.update(layout.bom_extract_knowledge_read_paths(root))
        else:
            read.add(str(root / layout.KNOWLEDGE) + "/**")
    if toggles["artifacts"]:
        if bom_extract:
            read.add(str(layout.run_deliverables_root(ws)) + "/**")
            read.add(str(ws / layout.RUN_NOTES_REL / node.run_key) + "/**")
        else:
            read.add(str(art) + "/**")
    # Specs / skills may cite JSON Schema files and rules outside the produce dirs.
    read.add(str(root / ".benchmark/schemas") + "/**")
    if not bom_extract:
        read.add(str(root / "harness/rules") + "/**")
    snapshot_glob = str(layout.node_dir(ws, node.run_key) / "results") + "/**"
    denied_read = [str(base / "_results") + "/**" for base in (art, layout.run_deliverables_root(ws))]
    denied_read.append(str(ws / "runs" / "*" / "results") + "/**")
    result_grants = []
    if _is_results_consumer(root, node, agent_key):
        read.add(snapshot_glob)
        result_grants.append(snapshot_glob)
    else:
        denied_read.append(snapshot_glob)

    write: set[str] = set()
    notes_glob = layout.agent_intermediate_write_glob(ws, node, node.run_key, agent_key)
    # Produces writers: access.write.produces (orthogonal to deliver.submit / primary). Others: notes only.
    if produces_write_enabled(node, agent_key):
        if bom_extract:
            write.add(notes_glob)
        else:
            write.add(str(layout.node_dir(ws, node.run_key)) + "/**")
        if node_uses_run_checklist(root, node):
            write.add(layout.node_checklist_write_glob(ws))
        for prod in node.produces:
            write.add(layout.produce_write_glob(ws, node, prod.path))
    else:
        # reviewer / primary orch / other non-writers: notes dir only
        write.add(notes_glob)
    if bound_form == "results":
        own_results = layout.results_area_write_glob(ws, node.id, agent_key, node)
        write.add(own_results)
        result_grants.append(own_results)
    denied = [
        str(art / "plan") + "/**",
        str(layout.node_dir(ws, node.run_key) / "results") + "/**",
    ]
    if node.rev:
        # rev k: originals and other revs in the produce dirs are write-denied; only rev k is writable
        from backend.workflow.revisions import split

        for d in sorted({produce_dir(p.path) for p in node.produces}):
            parent = art / d
            for item in sorted(parent.iterdir()) if parent.is_dir() else []:
                if split(item.name)[1] != node.rev:
                    denied.append(str(item) + ("/**" if item.is_dir() else ""))
    return Scope(sorted(read), sorted(write), denied, toggles,
                 denied_read_globs=denied_read, result_read_grants=result_grants)


def work_tools(root: Path, node: Node, agent: str, contract) -> list[str]:
    from backend.workflow.config import load_spec

    spec = node.spec_binding(root, agent)
    visible = set(contract.readonly_tools)
    if node.is_writer(agent):
        specs = [spec, *(load_spec(root, p.spec) for p in node.produces if p.spec)]
        if any((s.result or {}).get("skeleton") or any(o.get("skeleton") for o in s.outputs.values())
               for s in specs):
            visible.add("spec_scaffold")
        if any(s.render for s in specs):
            visible.add("spec_render")
    if spec.form == "results" and (spec.result or {}).get("skeleton"):
        visible.add("spec_scaffold")
    whitelist = node.agents[agent].tools.mcp_allow.get(layout.WORK_SERVER)
    if whitelist is not None:
        visible.intersection_update(whitelist)
    return sorted((visible - set(contract.deny_tools)) | set(contract.lifecycle_tools))
