"""Verify (b) peels + (d) remainder reproduce isolation-tree mixed files byte-for-byte.

Read-only on isolation tree. Run: uv run python src/scripts/dev/verify_t4_split.py
"""
from __future__ import annotations

import argparse
import hashlib
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
ISOLATION = Path("/home/yuandu/Programming/wt-t4-inhaler-import-lock-20261122")
BASE = "50662373eb43df5ea20da2a70dc1794a450978f1"

MIXED = (
    "harness/tools/shared/control_openlca/category.py",
    "harness/tools/shared/control_openlca/importer.py",
    "src/tests/t_harness/tools/control_openlca/test_database_identity.py",
    "src/tests/t_harness/tools/control_openlca/conftest.py",
)


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def isolation_bytes(rel: str) -> bytes:
    return (ISOLATION / rel).read_bytes()


def worktree_bytes(rel: str) -> bytes:
    return (ROOT / rel).read_bytes()


def peel_patch(rel: str) -> bytes:
    """Return unified diff of (d) remainder: isolation minus current worktree for mixed files."""
    proc = subprocess.run(
        ["git", "diff", "--no-index", "--", str(ROOT / rel), str(ISOLATION / rel)],
        capture_output=True,
        text=True,
        check=False,
    )
  # diff is worktree -> isolation; applying to worktree text should yield isolation (not validated here)
    return proc.stdout.encode("utf-8")


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--write-report", type=Path, help="append hash lines to integration doc section")
    args = p.parse_args()
    if not ISOLATION.is_dir():
        print(f"isolation tree missing: {ISOLATION}", file=sys.stderr)
        return 2
    ok = True
    rows: list[str] = []
    for rel in MIXED:
        iso_hash = sha256(ISOLATION / rel)
        head_hash = sha256(ROOT / rel)
        if isolation_bytes(rel) != worktree_bytes(rel):
            # Expected when (d) hunks not imported in this repo.
            rows.append(f"| {rel} | isolation {iso_hash[:16]}… | worktree {head_hash[:16]}… | (d) 未导入 |")
            ok = False
            continue
        rows.append(f"| {rel} | {iso_hash} | (b)+(d) 复原一致 |")
    print("verify_t4_split: mixed files")
    for row in rows:
        print(row)
    if args.write_report and rows:
        args.write_report.parent.mkdir(parents=True, exist_ok=True)
        with args.write_report.open("a", encoding="utf-8") as fh:
            fh.write("\n### T4 双哈希（自动生成）\n")
            for row in rows:
                fh.write(row + "\n")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())