# ruff: noqa: E402
"""Run a product spec's checks on files (harness-arch-v6 §7.4).

    uv run python -m harness.tools.shared.spec_runtime.cli check lca-mapping \\
      --slot mapping_json=workspace/artifacts/mapping/mapping.json --slot lci_dir=workspace/artifacts/mapping/LCI \\
      --input bom_json=workspace/artifacts/bom/bom.json --workspace workspace --repo-root .

Prints the findings JSON; exit code 1 when any block finding exists, 2 on usage errors.
"""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

# File-path invocation (`python harness/tools/shared/spec_runtime/cli.py`) puts the script dir, not the repo root,
# first on sys.path; add the repo root (4 levels up: spec_runtime/shared/tools/harness/<repo>) so ``harness`` imports.
_REPO_ROOT = Path(__file__).resolve().parents[4]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from harness.tools.shared.spec_runtime.package import (
    load_product_package,
    load_product_spec,
)
from harness.tools.shared.spec_runtime.product import check_product


def _pairs(values: list[str], flag: str) -> dict[str, Path]:
    out: dict[str, Path] = {}
    for raw in values:
        key, sep, value = raw.partition("=")
        if not sep or not key or not value:
            raise SystemExit(f"{flag} expects slot=path, got {raw!r}")
        out[key] = Path(value).resolve()
    return out


def _infer_workspace(outputs: dict[str, Path]) -> Path | None:
    """Without --workspace: the parent of the ``artifacts`` directory the slot paths live under, if any."""
    for path in outputs.values():
        for parent in path.parents:
            if parent.name == "artifacts":
                return parent.parent
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="spec_runtime.cli")
    sub = parser.add_subparsers(dest="cmd", required=True)
    chk = sub.add_parser("check", help="check product files against a product spec")
    chk.add_argument("spec", help="product spec id (or a package directory with --package)")
    chk.add_argument("--package", action="store_true", help="treat SPEC as a package directory path")
    chk.add_argument("--slot", action="append", default=[], help="slot=path (repeatable)")
    chk.add_argument("--input", action="append", default=[], help="input slot=path (repeatable)")
    chk.add_argument("--workspace", default=None, help="workspace root (ProductCheckContext.workspace)")
    chk.add_argument("--repo-root", default=None, help="repo root (unused for knowledge; knowledge = <workspace>/input/knowledge)")
    args = parser.parse_args(argv)
    repo = Path(args.repo_root).resolve() if args.repo_root else Path.cwd().resolve()
    try:
        spec = (load_product_package(repo, Path(args.spec).resolve()) if args.package
                else load_product_spec(repo, args.spec))
    except ValueError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 2
    outputs = _pairs(args.slot, "--slot")
    workspace = Path(args.workspace).resolve() if args.workspace else _infer_workspace(outputs)
    gate = check_product(repo, spec, outputs=outputs, inputs=_pairs(args.input, "--input"),
                         workspace=workspace, repo_root=repo)
    print(json.dumps({"ok": gate.block_count == 0, "spec": spec.id, "digest": gate.digest,
                      "findings": [asdict(f) for f in gate.items]}, ensure_ascii=False, indent=2))
    return 1 if gate.block_count else 0


if __name__ == "__main__":
    sys.exit(main())
