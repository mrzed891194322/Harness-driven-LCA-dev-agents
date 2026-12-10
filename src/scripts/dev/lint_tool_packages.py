"""Tool package lint (harness-arch-v6 §3.4 / D20).

Usage: lint_tool_packages.py [--root <project root | staged tool package dir>] [--probe] [--only <id>]
(--probe on a staged copy needs the server to locate its project itself; probe from the project root.)
Checks: ① .mcp.json servers ↔ harness.yaml servers one to one; ② readonly/write/deny/lifecycle disjoint and
without duplicates; ③ every skills/*/SKILL.md has frontmatter name + description; ④ user packages never
declare the system actions send/deliver/node_status nor lifecycle tools; ⑤ --probe starts each stdio server,
calls tools/list and requires every tool to sit in exactly one permission class.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / "src"), str(ROOT), str(Path(__file__).parent)]

from _lint_root import project_for  # noqa: E402

from harness.tools._adapter.adapter import (  # noqa: E402
    SYSTEM_ACTIONS,
    PluginAdapterError,
    list_plugins,
    load_plugin,
)

HOST = "harness_control"
CLASSES = ("readonly_tools", "write_tools", "deny_tools", "lifecycle_tools")


def _frontmatter(path: Path) -> dict:
    text = path.read_text(encoding="utf-8")
    if not text.startswith("---"):
        return {}
    try:
        return yaml.safe_load(text.split("---", 2)[1]) or {}
    except yaml.YAMLError:
        return {}


def probe(server) -> list[str]:
    """Initialize + tools/list over stdio; returns tool names."""
    msgs = [{"jsonrpc": "2.0", "id": 1, "method": "initialize",
             "params": {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "lint", "version": "0"}}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}]
    data = "".join(json.dumps(m) + "\n" for m in msgs)
    proc = subprocess.run([server.command, *server.args], input=data, capture_output=True, text=True, timeout=60,
                          env={**__import__("os").environ, **server.env}, cwd=ROOT)
    for line in proc.stdout.splitlines():
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        if msg.get("id") == 2:
            return [t["name"] for t in (msg.get("result") or {}).get("tools", [])]
    raise RuntimeError(f"no tools/list reply (exit {proc.returncode}): {proc.stderr[-300:]}")


def lint_one(root: Path, pid: str, *, do_probe: bool) -> list[str]:
    errs: list[str] = []
    pkg = root / "harness/tools" / pid
    try:
        plugin = load_plugin(root, pid, allow_host_binding=pid == HOST)
    except (PluginAdapterError, OSError, ValueError) as exc:
        return [f"{pid}: {exc}"]
    hy = pkg / "harness.yaml"
    declared = set(((yaml.safe_load(hy.read_text(encoding="utf-8")) or {}).get("servers") or {})) if hy.is_file() else set()
    mcp = {s.name for s in plugin.mcp_servers}
    for name in sorted(mcp - declared):
        errs.append(f"{pid}: MCP server {name!r} 在 harness.yaml servers 里没有权限清单")
    for name in sorted(declared - mcp):
        errs.append(f"{pid}: harness.yaml servers.{name} 没有对应的 MCP server")
    for server in plugin.mcp_servers:
        perms = server.permissions
        seen: dict[str, str] = {}
        for cls in CLASSES:
            vals = list(getattr(perms, cls))
            for dup in sorted({v for v in vals if vals.count(v) > 1}):
                errs.append(f"{pid}: servers.{server.name}.{cls} 重复 {dup!r}")
            for v in vals:
                if v in seen and seen[v] != cls:
                    errs.append(f"{pid}: servers.{server.name}: {v!r} 同时在 {seen[v]} 和 {cls}")
                seen[v] = cls
        if pid != HOST:
            bad = SYSTEM_ACTIONS & set(seen)
            if bad:
                errs.append(f"{pid}: 用户工具包不得声明系统动作 {sorted(bad)}")
            if perms.lifecycle_tools:
                errs.append(f"{pid}: 用户工具包不得声明 lifecycle_tools")
        if do_probe:
            try:
                names = probe(server)
            except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
                errs.append(f"{pid}: probe {server.name}: {exc}")
                continue
            for n in sorted(set(names) - set(seen)):
                errs.append(f"{pid}: servers.{server.name}: 工具 {n!r} 未归入任何权限类")
    for skill in sorted((pkg / "skills").glob("*/SKILL.md")):
        fm = _frontmatter(skill)
        for key in ("name", "description"):
            if not str(fm.get(key) or "").strip():
                errs.append(f"{skill}: frontmatter 缺少 {key}")
    return errs


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--probe", action="store_true")
    parser.add_argument("--only", action="append", default=[], help="lint only these package ids (repeatable)")
    args = parser.parse_args(argv)
    errs: list[str] = []
    with project_for(args.root, kind="tools") as (proj, ids):
        for pid in ids or [p for p in list_plugins(proj) if not args.only or p in args.only]:
            found = lint_one(proj, pid, do_probe=args.probe)
            print(("✗ " if found else "✓ ") + pid)
            errs.extend(found)
    for e in errs:
        print(e, file=sys.stderr)
    return 1 if errs else 0


if __name__ == "__main__":
    raise SystemExit(main())
