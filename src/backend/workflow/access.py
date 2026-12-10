"""Per-agent read/write scope (harness-arch-v6 §4.5, D12, D18, D22).

Compiled for one agent of one queue item, from its agent file only:

* read  = plan, ``requires``, this node's slots, knowledge / artifacts toggles (agent ``access.read``),
  mounted tool package dirs, ``harness/specs`` + ``harness/rules``, the agent's own dir
  ``runs/<workflow>/<node>/<agent>/`` and the paths granted by messages it received (``files``);
* write = only a worker with ``writes``: its slot paths (a file slot grants that file; a dir slot grants the
  dir and its contents, never the parent, O7) + its own dir. Reviewer / orchestrator / workers without
  ``writes`` have no write root at all (O5);
* every other path under ``runs/<workflow>/<node>/`` (other agents, ``messages/``, ``messages/files/``) is
  read-denied; own dir and message grants pierce that deny via ``read_grants`` (PathGuard grant rule).

Host locks: the plan is readable and never writable; openLCA writes stay in ``OPENLCA_PROJECT_CATEGORY``
(control_openlca). The result feeds pi-runtime's PathGuard and the system tool server; nothing here goes
into the prompt.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from backend.workflow import layout
from backend.workflow.config import Node

READ_TOGGLES = ("knowledge", "artifacts")  # default on
LOCKED = ("plan_readable", "write_only_own_slots", "openlca_project_category")


@dataclass(frozen=True)
class Scope:
    read_globs: list[str]
    write_globs: list[str]
    denied_write_globs: list[str]
    toggles: dict[str, bool] = field(default_factory=dict)
    locked: tuple[str, ...] = LOCKED
    denied_read_globs: list[str] = field(default_factory=list)
    read_grants: list[str] = field(default_factory=list)


def produce_dir(path: str) -> str:
    """Top artifacts dir of a slot path (``bom/bom.json`` -> ``bom``)."""
    first = PurePosixPath(path).parts[0] if PurePosixPath(path).parts else ""
    if not first or first in ("..", ".") or first == "plan":
        raise ValueError(f"invalid slot path {path!r}")
    return first


def merge_toggles(*layers) -> dict[str, bool]:
    toggles = {name: True for name in READ_TOGGLES}
    for layer in layers:
        for key, value in layer.read.items():
            if key in toggles:
                toggles[key] = bool(value)
    return toggles


def slot_is_dir(root: Path, node: Node, slot: str) -> bool:
    from backend.workflow.config import load_spec

    meta = load_spec(root, node.produces.spec).outputs.get(slot, {})
    return meta.get("role") == "dir"


def slot_globs(root: Path, node: Node, slot: str, art: Path) -> list[str]:
    """Write grant of one slot: the file itself, or the dir + its contents (D22 O7)."""
    target = art / node.slot_path(slot)
    return [str(target) + "/**"] if slot_is_dir(root, node, slot) else [str(target)]


def compute_scope(root: Path, node: Node, agent: str, workspace: Path | None = None,
                  message_grants: list[str] | None = None) -> Scope:
    ws = workspace or (root / layout.WORKSPACE)
    art = ws / "artifacts"
    cfg = node.agent(agent)
    toggles = merge_toggles(cfg.access)
    own = layout.agent_dir(ws, node.run_path, agent)
    read = {str(art / "plan") + "/**", str(own) + "/**",
            str(root / layout.SPECS) + "/**", str(root / layout.RULES) + "/**"}
    if cfg.tools and cfg.kind != "orchestrator":
        from harness.tools._adapter import resolve_plugins

        for plugin in resolve_plugins(root, list(cfg.tools)):
            read.add(str(plugin.root) + "/**")
    for req in node.requires:
        read.add(str(art / req))
        read.add(str(art / req) + "/**")
    for rel in node.produces.slots.values():
        read.add(str(art / rel))
        read.add(str(art / rel) + "/**")
    if toggles["knowledge"]:
        read.add(str(root / layout.KNOWLEDGE) + "/**")
    if toggles["artifacts"]:
        read.add(str(art) + "/**")
    grants = [str(own) + "/**"]
    for rel in message_grants or []:
        path = ws / rel
        grants.extend((str(path), str(path) + "/**"))
    read.update(grants)

    write: list[str] = []
    if node.is_writer(agent):
        for slot in cfg.writes:
            write.extend(slot_globs(root, node, slot, art))
        write.append(str(own) + "/**")
    denied = [str(art / "plan") + "/**"]
    if node.rev:
        # rev k: originals and other revs in the produce dirs are write-denied; only rev k is writable
        from backend.workflow.revisions import split

        for d in sorted({produce_dir(p) for p in node.produces.slots.values()}):
            parent = art / d
            for item in sorted(parent.iterdir()) if parent.is_dir() else []:
                if split(item.name)[1] != node.rev:
                    denied.append(str(item) + ("/**" if item.is_dir() else ""))
    denied_read = [str(layout.node_dir(ws, node.run_path) / "*") + "/**"]
    return Scope(sorted(read), sorted(dict.fromkeys(write)), denied, toggles,
                 denied_read_globs=denied_read, read_grants=sorted(dict.fromkeys(grants)))


def system_tools(root: Path, node: Node, agent: str) -> list[str]:
    """Visible ``harness_control`` actions for one agent (D20): role-filtered, not configurable."""
    from backend.workflow.config import load_spec

    kind = node.kind(agent)
    if kind == "orchestrator":
        return ["deliver", "node_status", "send"]
    visible = {"send"}
    if node.is_writer(agent):
        visible |= {"spec_inspect", "spec_validate"}
        spec = load_spec(root, node.produces.spec)
        own = node.agent(agent).writes
        if any(spec.outputs.get(s, {}).get("skeleton") for s in own):
            visible.add("spec_scaffold")
        if any(spec.outputs.get(s, {}).get("role") == "derived" for s in own):
            visible.add("spec_render")
    return sorted(visible)
