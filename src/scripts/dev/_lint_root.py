"""Shared --root handling for the package lints (harness-arch-v6 §10.6 / §10.7.6).

``--root`` is either a project root (has ``harness/``) or one staged package directory. A staged package is
checked inside a throwaway project that links this repo's ``harness/{rules,specs,tools,knowledge}``.
"""
from __future__ import annotations

import shutil
import tempfile
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


@contextmanager
def project_for(path: Path, *, kind: str):
    """Yield (project_root, [package ids]) for ``kind`` = workflows | tools."""
    path = path.resolve()
    marker = "workflow.yaml" if kind == "workflows" else "harness.yaml"
    if not (path / marker).is_file() and (path / "harness").is_dir():
        yield path, None
        return
    with tempfile.TemporaryDirectory(prefix=f"lint-{kind}-") as tmp:
        proj = Path(tmp)
        for sub in ("rules", "specs", "tools", "knowledge", "workflows"):
            src = ROOT / "harness" / sub
            if sub == kind:
                (proj / "harness" / sub).mkdir(parents=True)
                if kind == "tools":
                    for child in src.iterdir():
                        if child.name != path.name:
                            (proj / "harness/tools" / child.name).symlink_to(child, target_is_directory=child.is_dir())
            elif src.is_dir():
                (proj / "harness").mkdir(exist_ok=True)
                (proj / "harness" / sub).symlink_to(src, target_is_directory=True)
        shutil.copytree(path, proj / "harness" / kind / path.name, ignore=shutil.ignore_patterns("__pycache__"))
        yield proj, [path.name]
