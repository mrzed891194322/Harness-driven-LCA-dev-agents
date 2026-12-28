"""Verify the same registry that backs the GUI, without launching any plugin."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "src"), str(ROOT)]

from backend.lca.definitions import Catalog
from backend.workflow import langsmith_disabled


def check(root: Path) -> bool:
    if not langsmith_disabled():
        print("LangSmith tracing must be off", file=sys.stderr)
        return False
    try:
        catalog = Catalog(root)
        if not catalog.workflows:
            raise ValueError("没有注册的工作流")
        for name, flow in catalog.workflows.items():
            print(f"✓ {name} → {flow.target}  prepare={flow.prepare}")
        for node in catalog.nodes.values():
            if not node.delivery:
                raise ValueError("缺少交卷人")
            print(
                f"✓ {node.id}: {node.output}, roles={list(node.agents)}, deliver={node.delivery.by}"
            )
    except (OSError, ValueError) as exc:
        print(exc, file=sys.stderr)
        return False
    return True


if __name__ == "__main__":
    raise SystemExit(0 if check(ROOT) else 1)
