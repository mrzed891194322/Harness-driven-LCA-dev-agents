"""Spec runtime (harness-arch-v6 §7, §5): product packages checked on files + the one message spec."""
import importlib.util as _ilu
import sys as _sys
from pathlib import Path as _Path

if _ilu.find_spec("backend") is None:  # standalone CLI: make the host package importable
    _sys.path.insert(0, str(_Path(__file__).resolve().parents[4] / "src"))

from harness.tools.shared.spec_runtime.digest import outputs_digest
from harness.tools.shared.spec_runtime.package import (
    load_message_package,
    load_product_spec,
    load_spec_package,
    scan_spec_id_conflicts,
)
from harness.tools.shared.spec_runtime.product import check_product

__all__ = [
    "check_product",
    "load_message_package",
    "load_product_spec",
    "load_spec_package",
    "outputs_digest",
    "scan_spec_id_conflicts",
]
