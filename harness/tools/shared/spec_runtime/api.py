"""Spec package runtime types (§5.4 P2 — types only; evaluate/forms in P3+)."""
from __future__ import annotations

from typing import Any, Literal

FormKind = Literal["workspace", "receipt", "results"]
SpecFormat = Literal["legacy", "package"]

PackageOutputSlot = dict[str, Any]
PackageChecksEntry = dict[str, Any]