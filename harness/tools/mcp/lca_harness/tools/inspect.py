"""Read the host-bound specification or the node's declared output specifications."""
from pathlib import Path

from harness.tools.shared.spec_runtime.evaluate import output_schema
from harness.tools.shared.spec_runtime.submit_tool import trusted_spec


def produce_specs(work):
    for produce in work.context["node_produces"]:
        ref = produce.get("spec")
        if ref:
            spec = trusted_spec(work.root, Path(ref).name)
            yield produce, spec


def inspect(work, subject="bound"):
    if subject == "node_produces":
        return {"produces": [{"path": p["path"], "slot": p.get("output") or "main",
                              "spec_id": spec.id, "form": spec.form, "schema": output_schema(spec, p.get("output") or "main", work.root)}
                             for p, spec in produce_specs(work)]}
    if subject != "bound":
        raise ValueError("unknown inspection subject")
    spec = work.binding.spec
    return {**work.binding.to_dict(), "routes": work.context["routes"], "output_schema": spec.schema_,
            "outputs": spec.outputs, "result": spec.result, "renderers": sorted(spec.render or {})}
