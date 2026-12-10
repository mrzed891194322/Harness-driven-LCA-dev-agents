"""Workflow package lint (harness-arch-v6 I9, D17/D18, D22 O7): layout, layered keys, references, reserved ids.

Usage: lint_workflow_packages.py [--root <project root | staged package dir>]
The loader (backend.workflow.config) is the single source of the rules; this lint adds the file-layout pass
(only workflow.yaml + nodes/<node>/{node.yaml, agents/*.yaml}) and reports every package instead of stopping
at the first failure.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / "src"), str(ROOT), str(Path(__file__).parent)]

from _lint_root import project_for  # noqa: E402

from backend.workflow.config import ConfigError, load_workflow  # noqa: E402


def layout_errors(pkg: Path) -> list[str]:
    errs: list[str] = []
    for entry in sorted(pkg.iterdir()):
        if entry.name == "__pycache__":
            continue
        if entry.name not in ("workflow.yaml", "nodes"):
            errs.append(f"{entry}: 包内只允许 workflow.yaml 和 nodes/")
    nodes = pkg / "nodes"
    if not nodes.is_dir():
        return errs + [f"{pkg}: 缺少 nodes/"]
    for node in sorted(nodes.iterdir()):
        if node.name == "__pycache__":
            continue
        if not node.is_dir():
            errs.append(f"{node}: nodes/ 下只允许节点目录（旧单文件布局已废弃）")
            continue
        if not (node / "node.yaml").is_file():
            errs.append(f"{node}: 缺少 node.yaml")
        for entry in sorted(node.iterdir()):
            if entry.name not in ("node.yaml", "agents", "__pycache__"):
                errs.append(f"{entry}: 节点目录只允许 node.yaml 和 agents/")
        agents = sorted((node / "agents").glob("*.yaml")) if (node / "agents").is_dir() else []
        if len(agents) < 2:
            errs.append(f"{node}/agents: 至少需要编排者 + 1 个子 agent 两个文件")
    return errs


def lint(root: Path, ids: list[str] | None = None) -> list[str]:
    base = root / "harness/workflows"
    ids = ids or sorted(p.name for p in base.iterdir() if (p / "workflow.yaml").is_file() or p.is_dir()
                        and p.name != "__pycache__" and not p.name.startswith("."))
    errs: list[str] = []
    for wid in ids:
        pkg = base / wid
        if not pkg.is_dir():
            continue
        found = layout_errors(pkg)
        if not found:
            try:
                load_workflow(root, wid)
            except (ConfigError, OSError, ValueError) as exc:
                found.append(str(exc))
        errs.extend(found)
        print(("✗ " if found else "✓ ") + wid)
    return errs


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args(argv)
    with project_for(args.root, kind="workflows") as (proj, ids):
        errs = lint(proj, ids)
    for e in errs:
        print(e, file=sys.stderr)
    return 1 if errs else 0


if __name__ == "__main__":
    raise SystemExit(main())
