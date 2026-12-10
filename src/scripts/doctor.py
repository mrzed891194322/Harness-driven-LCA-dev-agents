#!/usr/bin/env python
"""npm run doctor -- v6 config self-check that needs no model call.

Loads every workflow package under harness/workflows/ (workflow.yaml + nodes/<node>/{node.yaml, agents/*.yaml}),
renders each agent's system prompt (orchestrator and sub-agents), runs the workflow / tool package lints and
checks that the harness-edit skill's links (references, interview lists, templates) exist. Any YAML, schema or
template error is printed with its file.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

_ROOT = next(p for p in Path(__file__).resolve().parents if (p / "pyproject.toml").is_file())
for _p in (_ROOT / "src", _ROOT, _ROOT / "src/scripts/dev"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))


def skill_links(root: Path) -> list[str]:
    """Relative links in .agents/skills/harness-edit/SKILL.md (and its references) must exist (§10.7.8)."""
    skill = root / ".agents/skills/harness-edit"
    errs = []
    for doc in [skill / "SKILL.md", *sorted((skill / "references").glob("*.md"))]:
        if not doc.is_file():
            continue
        for target in re.findall(r"\]\(([^)#\s]+)(?:#[^)]*)?\)", doc.read_text(encoding="utf-8")):
            if "://" in target or target.startswith("mailto:"):
                continue
            if not (doc.parent / target).exists():
                errs.append(f"{doc.relative_to(root)}: 链接不存在 {target}")
    return errs


def check(root: Path) -> bool:
    import lint_tool_packages
    import lint_workflow_packages

    from backend.workflow import langsmith_disabled
    from backend.workflow.config import ConfigError, list_workflows, load_workflow
    from backend.workflow.inject import Injector

    ok = True
    if langsmith_disabled():
        print("✓ LangSmith tracing off")
    else:
        print("✗ LangSmith tracing is not disabled (LANGCHAIN_TRACING_V2/LANGSMITH_TRACING or an API key is set)")
        ok = False
    injector = Injector(root)
    for name in list_workflows(root):
        try:
            _wf, nodes = load_workflow(root, name)
            for node in nodes:
                for agent in node.all_agents:
                    injector.system(node, agent)
        except (ConfigError, OSError, ValueError) as exc:
            print(f"✗ {name}: {exc}")
            ok = False
            continue
        print(f"✓ {name}: {len(nodes)} node(s), {sum(len(n.all_agents) for n in nodes)} agent(s)")
    print("-- workflow packages")
    errs = lint_workflow_packages.lint(root)
    print("-- tool packages")
    for pid in lint_tool_packages.list_plugins(root):
        found = lint_tool_packages.lint_one(root, pid, do_probe=False)
        print(("✗ " if found else "✓ ") + pid)
        errs += found
    errs += skill_links(root)
    for e in errs:
        print(f"✗ {e}")
    return ok and not errs


def main(argv: list[str] | None = None) -> int:
    del argv
    return 0 if check(_ROOT) else 1


if __name__ == "__main__":
    raise SystemExit(main())
