"""Write a declared skeleton to exactly one slot path of this node."""
from pathlib import Path

from harness.tools.shared.spec_runtime.package import _rel_pkg, load_product_spec


def slot_target(work, slot):
    spec = load_product_spec(work.root, work.context["for_spec"])
    if slot not in spec.outputs or slot not in work.context["slot_paths"]:
        raise ValueError(f"unknown slot {slot!r}")
    return spec, spec.outputs[slot], Path(work.context["slot_paths"][slot])


def scaffold(work, slot):
    if slot not in work.context.get("own_slots", []):
        raise PermissionError("slot is not in your writes")
    spec, meta, target = slot_target(work, slot)
    if not meta.get("skeleton"):
        raise ValueError("slot has no skeleton")
    path = work.guard.write_target(target)
    from harness.tools.shared.lca_report import programmatic_report, scaffold_report

    if programmatic_report(spec.id, slot=slot):
        return scaffold_report(work, path)
    source = _rel_pkg(work.root / spec.path, meta["skeleton"])
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as out:
        out.write(source.read_bytes())
    return {"path": str(path)}
