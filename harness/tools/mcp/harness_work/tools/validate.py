"""Read-only validation using the same evaluator as submit."""
from dataclasses import asdict
from pathlib import Path

from harness.tools.shared.spec_runtime.evaluate import node_gate
from harness.tools.shared.spec_runtime.submit_evaluate import _restore_node, evaluate


def decision(work, payload, purpose):
    return evaluate(work.binding, payload, work.context, repo_root=work.root, mode="tool", purpose=purpose)


def validate(work, payload=None, subject="bound"):
    if subject == "node_produces":
        ctx = dict(work.context)
        _restore_node(ctx, work.root)
        gate = node_gate(Path(ctx["workspace"]), ctx["node"], ctx["specs"], mode="tool", purpose="validate", repo_root=work.root)
        return {"ok": gate.block_count == 0, "node_gate": asdict(gate)}
    if subject != "bound":
        raise ValueError("unknown validation subject")
    dec = decision(work, payload or {}, "validate")
    return {"ok": dec.ok, "findings": [asdict(f) for f in dec.findings], "gate_digest": dec.gate_digest}
