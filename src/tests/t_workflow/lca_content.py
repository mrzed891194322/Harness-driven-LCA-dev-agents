"""Valid LCA slot content for fake agents (from the spec packages' tests/valid fixtures), rev-aware."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

from backend.workflow import revisions
from backend.workflow.config import load_spec
from harness.tools.shared.spec_runtime.render_check import load_renderer

SPECS = Path("harness/specs")


def report_files(root: Path, rev: int, previous: bool = False) -> dict[str, str]:
    """An internal redo re-runs the same study, preserving earlier raw and report files."""
    folder = root / SPECS / "lca-report/tests/valid/full"
    files = {}
    for path in folder.rglob("*"):
        if path.is_file():
            rel = "report/" + path.relative_to(folder).as_posix()
            text = path.read_text(encoding="utf-8")
            if rev:
                text = text.replace("raw/", f"raw.rev{rev}/")
            files[revisions.rev_path(rel, rev)] = text
    inputs = {}
    for slot, name in [("report_json", "lca_report"), ("results", "results"), ("calc_plan", "calculation-plan"),
                       ("analysis_json", "analysis")]:
        path = revisions.rev_path(f"report/{name}.json", rev)
        inputs[slot] = json.loads(files[path])
        if slot == "report_json" and previous:
            older = folder.parent / "rev1/lca_report.rev1.json"
            revision = json.loads(older.read_text())["revision"]
            revision["prior_diff"][0].update(previous_raw="input/previous/report/raw/a.json",
                                              current_raw=revisions.rev_path("report/raw/a.json", rev))
            inputs[slot]["revision"] = revision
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
        if spec in {"lca-analysis", "lca-report"}:
            art = req.workspace / "artifacts"
            rev = req.node.rev
            files = report_files(root, rev, previous=(req.workspace / "input/previous").exists())
            rel = target.relative_to(art).as_posix()
            for key, text in files.items():
                if key == rel or key.startswith(rel + "/"):
                    write_files(art, {key: text})
            return
        source = {"bom_json": valid / "bom.json", "bom_md": valid / "bom.md",
                  "validation_json": valid / "model-validation.json",
                  "mapping_json": valid / "mapping.json", "lci_dir": valid / "LCI"}[slot]
        if source.is_dir():
            if target.exists():
                shutil.rmtree(target)
            shutil.copytree(source, target)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)

    return write
