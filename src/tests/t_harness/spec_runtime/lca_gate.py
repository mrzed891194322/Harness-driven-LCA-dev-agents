"""v6 helper for the LCA spec package tests: stage fixtures into a throwaway project, run check_product directly."""
from __future__ import annotations

import json
import shutil
from dataclasses import asdict
from pathlib import Path

import pytest

from backend.workflow import revisions
from harness.tools.shared.spec_runtime.package import load_product_spec
from harness.tools.shared.spec_runtime.product import check_product
from harness.tools.shared.spec_runtime.render_check import load_renderer

REPO = Path(__file__).resolve().parents[4]
SLOTS = {
    "lca-bom": {"bom_json": "bom/bom.json", "bom_md": "bom/bom.md"},
    "lca-mapping": {"mapping_json": "mapping/mapping.json", "lci_dir": "mapping/LCI", "validation_json": "mapping/model-validation.json"},
    "lca-analysis": {"calc_plan": "report/calculation-plan.json", "results": "report/results.json",
                     "raw_dir": "report/raw", "analysis_json": "report/analysis.json"},
    "lca-report": {"analysis_json": "report/analysis.json", "report_json": "report/lca_report.json", "report_md": "report/lca_report.md",
                   "calc_plan": "report/calculation-plan.json", "results": "report/results.json",
                   "raw_dir": "report/raw"},
}
VALID = {"lca-analysis": "valid", "lca-bom": "valid", "lca-mapping": "valid", "lca-report": "valid/full"}


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "proj"
    shutil.copytree(REPO / "harness/specs", root / "harness/specs", ignore=shutil.ignore_patterns("__pycache__"))
    (root / "harness/knowledge").mkdir(parents=True)
    (root / "workspace/artifacts").mkdir(parents=True)
    (root / "workspace/input/knowledge/uploads").mkdir(parents=True)
    (root / "workspace/input/knowledge/standard").mkdir(parents=True)
    (root / "workspace/input/bom").mkdir(parents=True)
    (root / "workspace/input/lci").mkdir(parents=True)
    return root


class Stage:
    """One node's slots under workspace/artifacts (rev-aware), copied from the package's tests/valid fixture."""

    def __init__(self, root: Path, spec_id: str, rev: int = 0):
        self.root, self.spec_id, self.rev = root, spec_id, rev
        self.spec = load_product_spec(root, spec_id)
        self.ws = root / "workspace"
        self.art = self.ws / "artifacts"
        self.pkg = root / "harness/specs" / spec_id
        self.fixture = self.pkg / "tests" / VALID[spec_id]
        self.paths = {s: self.art / revisions.rev_path(p, rev) for s, p in SLOTS[spec_id].items()}
        for slot, path in self.paths.items():
            src = self.fixture / Path(SLOTS[spec_id][slot]).name
            if src.is_dir():
                shutil.copytree(src, path)
            elif src.is_file():
                path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(src, path)
        self.folder = next(iter(self.paths.values())).parent

    def save(self, slot: str, doc) -> None:
        self.paths[slot].write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")

    def render(self, slot: str = "report_md", renderer: str = "lca-report-md") -> None:
        fn = load_renderer(self.root, self.spec, renderer)
        block = self.spec.render[renderer]
        inputs = {s: json.loads(self.paths[s].read_text(encoding="utf-8")) for s in block["inputs"]}
        self.paths[slot].write_text(fn(inputs), encoding="utf-8")

    def gate(self, inputs: dict[str, Path | None] | None = None) -> dict:
        upstream = {s: path for s, path in self.paths.items() if s in self.spec.inputs}
        outputs = {s: path for s, path in self.paths.items() if s in self.spec.outputs}
        if self.spec_id == "lca-report":
            defaults = {"validation_json": ("lca-mapping", "model-validation.json"),
                        "bom_json": ("lca-bom", "bom.json"), "mapping_json": ("lca-mapping", "mapping.json")}
            for name, (owner, filename) in defaults.items():
                upstream[name] = self.pkg.parent / owner / "tests/valid" / filename
        upstream.update(inputs or {})
        g = check_product(self.root, self.spec, outputs=outputs, inputs=upstream, workspace=self.ws,
                          repo_root=self.root)
        findings = [asdict(f) for f in g.items]
        return {"accepted": g.block_count == 0, "findings": findings,
                "warnings": [f for f in findings if f["severity"] == "warn"]}
