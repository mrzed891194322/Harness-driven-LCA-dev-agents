"""Read this node's product spec and its resolved slot paths."""
from harness.tools.shared.spec_runtime.package import load_product_spec
from harness.tools.shared.spec_runtime.product import output_schema


def inspect(work, subject="bound"):
    if subject not in ("bound", "node_produces"):
        raise ValueError("unknown inspection subject")
    spec = load_product_spec(work.root, work.context["for_spec"])
    slots = work.context["slot_paths"]
    return {"spec_id": spec.id, "version": spec.version,
            "slots": [{"slot": s, "path": p, "role": spec.outputs[s].get("role"),
                       "schema": output_schema(work.root, spec, s)} for s, p in slots.items()],
            "renderers": sorted(spec.render or {})}
