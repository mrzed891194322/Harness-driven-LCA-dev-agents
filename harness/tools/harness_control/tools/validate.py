"""Read-only product check on the current slot files (same entry as the host's deliver exit=submit)."""
from dataclasses import asdict
from pathlib import Path

from harness.tools.shared.spec_runtime.package import load_product_spec
from harness.tools.shared.spec_runtime.product import check_product


def validate(work):
    ctx = work.context
    spec = load_product_spec(work.root, ctx["for_spec"])
    gate = check_product(work.root, spec, outputs={s: Path(p) for s, p in ctx["slot_paths"].items()},
                         inputs={s: (Path(p) if p else None) for s, p in (ctx.get("inputs") or {}).items()},
                         workspace=Path(ctx["workspace"]), repo_root=work.root)
    return {"ok": gate.block_count == 0, "findings": [asdict(f) for f in gate.items], "digest": gate.digest}
