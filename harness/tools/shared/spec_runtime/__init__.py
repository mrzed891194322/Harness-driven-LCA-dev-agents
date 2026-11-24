"""Spec package loading, hashing, and validation kernel (v2.1 §3.1, §5.4–5.5)."""

from harness.tools.shared.spec_runtime.binding import compile_binding
from harness.tools.shared.spec_runtime.digest import outputs_digest
from harness.tools.shared.spec_runtime.evaluate import evaluate_outputs, node_gate
from harness.tools.shared.spec_runtime.package import (
    canonical_package_hash,
    load_spec_package,
    rules_hash,
    scan_spec_id_conflicts,
)
from harness.tools.shared.spec_runtime.submit_evaluate import Decision, evaluate

__all__ = [
    "canonical_package_hash",
    "compile_binding",
    "Decision",
    "evaluate",
    "evaluate_outputs",
    "load_spec_package",
    "node_gate",
    "outputs_digest",
    "rules_hash",
    "scan_spec_id_conflicts",
]