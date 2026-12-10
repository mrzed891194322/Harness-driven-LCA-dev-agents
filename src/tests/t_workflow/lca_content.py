"""Valid LCA slot content for fake agents (from the spec packages' tests/valid fixtures), rev-aware."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

from backend.workflow import revisions
from backend.workflow.config import load_spec
from harness.tools.shared.spec_runtime.render_check import load_renderer

SPECS = Path("harness/specs")


def report_files(root: Path, rev: int) -> dict[str, str]:
    """``report/<name>`` → text for one rev (report_md rendered with the package renderer)."""
    folder = root / SPECS / "lca-report/tests/valid" / ("rev1" if rev else "full")
    files = {
        "report/" + path.relative_to(folder).as_posix().replace(".rev1", f".rev{rev}"):
            path.read_text(encoding="utf-8").replace(".rev1", f".rev{rev}")
        for path in folder.rglob("*") if path.is_file()
    }
    inputs = {}
    for slot, name in [("report_json", "lca_report"), ("results", "results"), ("calc_plan", "calculation-plan")]:
        path = revisions.rev_path(f"report/{name}.json", rev)
        inputs[slot] = json.loads(files[path])
        if slot == "report_json":
            inputs[slot]["functional_unit_alignment"][0]["item_ids"] = []
            files[path] = json.dumps(inputs[slot], ensure_ascii=False)
    renderer = load_renderer(root, load_spec(root, "lca-report"), "lca-report-md")
    files[revisions.rev_path("report/lca_report.md", rev)] = renderer(inputs)
    return files


def write_files(art: Path, files: dict[str, str]) -> None:
    for rel, text in files.items():
        (art / rel).parent.mkdir(parents=True, exist_ok=True)
        (art / rel).write_text(text, encoding="utf-8")


def lca_content(root: Path):
    """FakeDriver ``content`` callback: writes one valid slot at its (rev-resolved) target."""

    def write(req, slot: str, target: Path) -> None:
        spec = req.node.produces.spec
        valid = root / SPECS / spec / "tests/valid"
        if spec == "lca-report":
            art = req.workspace / "artifacts"
            rev = req.node.rev
            # revise-lca at rev 0 still needs a revision block when input/previous exists (R3).
            if rev == 0 and (req.workspace / "input" / "previous").exists():
                files = {
                    key.replace(".rev1", ""): text.replace(".rev1", "")
                    for key, text in report_files(root, 1).items()
                }
            else:
                files = report_files(root, rev)
            rel = target.relative_to(art).as_posix()
            for key, text in files.items():
                if key == rel or key.startswith(rel + "/"):
                    write_files(art, {key: text})
            return
        source = {"bom_json": valid / "bom.json", "bom_md": valid / "bom.md",
                  "mapping_json": valid / "mapping.json", "lci_dir": valid / "LCI"}[slot]
        if source.is_dir():
            if target.exists():
                shutil.rmtree(target)
            shutil.copytree(source, target)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)

    return write
