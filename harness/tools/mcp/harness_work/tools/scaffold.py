"""Write a skeleton to exactly one host-declared result or output slot."""
from pathlib import Path

from harness.tools.mcp.harness_work.tools.inspect import produce_specs
from harness.tools.shared.spec_runtime.package import _rel_pkg


def slot_target(work, slot):
    matches = []
    for p, spec in produce_specs(work):
        if (p.get("output") or "main") != slot:
            continue
        for owner in (spec, work.binding.spec):
            if slot in owner.outputs:
                matches.append((owner, owner.outputs[slot], Path(work.context["artifacts_root"]) / p["path"]))
                break
    if len(matches) != 1:
        raise ValueError(f"expected one bound output for slot {slot!r}")
    return matches[0]


def scaffold(work, slot=None):
    spec = work.binding.spec
    if slot is None and spec.form == "results":
        meta = spec.result or {}
        filename = meta.get("filename")
        if not filename or Path(filename).name != filename:
            raise ValueError("invalid result filename")
        target = Path(work.context["results_area"]) / filename
    else:
        if not work.context["is_writer"]:
            raise PermissionError("output slot requires writer access")
        spec, meta, target = slot_target(work, slot or "main")
    if not meta.get("skeleton"):
        raise ValueError("slot has no skeleton")
    source = _rel_pkg(work.root / spec.path, meta["skeleton"])
    if not work.guard.can_read(source):
        raise PermissionError(source)
    path = work.guard.write_target(target)
    data = source.read_bytes()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as out:
        out.write(data)
    return {"path": str(path)}
