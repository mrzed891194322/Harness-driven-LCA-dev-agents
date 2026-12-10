"""outputs_digest directory slot sensitivity (v6: {slot: path}, used for reviewed_digest)."""
from __future__ import annotations

import json
from pathlib import Path

from harness.tools.shared.spec_runtime.digest import outputs_digest


def test_dir_slot_digest_changes_on_any_file(tmp_path: Path):
    art = tmp_path / "ws/artifacts"
    lci = art / "mapping/LCI"
    lci.mkdir(parents=True)
    (lci / "a.json").write_text("{}", encoding="utf-8")
    slots = {"lci_dir": lci}
    d1 = outputs_digest(slots, art)
    (lci / "b.json").write_text(json.dumps({"x": 1}), encoding="utf-8")
    d2 = outputs_digest(slots, art)
    assert d1 != d2
    assert outputs_digest(slots, art) == d2  # stable
