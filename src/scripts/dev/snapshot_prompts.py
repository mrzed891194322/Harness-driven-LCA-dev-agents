"""离线渲染工作流提示词与 HEAD submit 工具 schema，写入快照目录。

用法：
  uv run python src/scripts/dev/snapshot_prompts.py
  uv run python src/scripts/dev/snapshot_prompts.py --out src/tests/snapshots/head-50662373
"""
from __future__ import annotations

import argparse
import asyncio
import importlib.util
import json
import os
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SRC = ROOT / "src"
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(SRC))

from backend.workflow import config as wf_config  # noqa: E402
from backend.workflow.config import Node, Spec, load_spec, load_workflow, list_workflows  # noqa: E402
from backend.workflow.inject import Injector  # noqa: E402
from backend.workflow import layout  # noqa: E402
from harness.tools.shared.spec_runtime.binding import (  # noqa: E402
    ALL_ARTIFACT_OUTCOMES,
    ALL_HANDOFF_OUTCOMES,
    ALL_VERDICT_OUTCOMES,
    compile_binding,
)

SNAPSHOT_WS = ROOT / "src/tests/fixtures/snapshot_workspace"
SNAPSHOT_WS_RUNTIME = ROOT / ".local/spec-v21-impl/snapshot-ws"


def _clone_snapshot_workspace(wf_id: str) -> Path:
    ws = SNAPSHOT_WS_RUNTIME / wf_id
    if ws.exists():
        shutil.rmtree(ws)
    ws.mkdir(parents=True)
    shutil.copytree(SNAPSHOT_WS / "artifacts", ws / "artifacts", dirs_exist_ok=True)
    shutil.copy2(SNAPSHOT_WS / "harness-test.env", ws / "harness-test.env")
    return ws
FIXTURE_TRIO_ORCH = (
    ROOT / "src/tests/fixtures/workflows/trio/harness/workflows/orchestrations/fixture-trio.yaml"
)
DEFAULT_OUT = ROOT / "src/tests/snapshots/head-50662373"
HEAD_COMMIT = "50662373eb43df5ea20da2a70dc1794a450978f1"
MANIFEST = "manifest.json"


def _canonical_json(data: object) -> str:
    return json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2) + "\n"


def _workflow_ids(root: Path) -> list[str]:
    ids = list_workflows(root)
    if FIXTURE_TRIO_ORCH.is_file():
        ids.append("fixture-trio")
    return sorted(set(ids))


def _load_all_nodes(root: Path, workflow_id: str) -> tuple[str, list[Node]]:
    if workflow_id == "fixture-trio":
        _, nodes = load_workflow(root, str(FIXTURE_TRIO_ORCH.relative_to(root)))
        return workflow_id, nodes
    _, nodes = load_workflow(root, workflow_id)
    return workflow_id, nodes


def _prepare_workspace(ws: Path, node: Node) -> None:
    (ws / "artifacts/plan").mkdir(parents=True, exist_ok=True)
    plan = ws / "artifacts/plan/main_plan.md"
    if not plan.is_file():
        plan.write_text("# 快照夹具计划\n\n固定内容，用于离线提示词快照生成。\n\nfixture\n", encoding="utf-8")
    art = ws / "artifacts"
    for req in node.requires:
        # plan/*.md besides main_plan are inputs-only; materializing them duplicates <plan> content.
        if req.startswith("plan/") and req != "plan/main_plan.md":
            continue
        target = art / req
        if req.endswith("/"):
            target.mkdir(parents=True, exist_ok=True)
        elif target.suffix == ".json":
            target.parent.mkdir(parents=True, exist_ok=True)
            if not target.is_file():
                target.write_text("{}", encoding="utf-8")
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            if not target.is_file():
                target.write_text("fixture\n", encoding="utf-8")
    layout.node_feedback_dir(ws, node.run_key, node.id).mkdir(parents=True, exist_ok=True)


def _specs_for_node(root: Path, node: Node) -> dict[str, Spec]:
    out: dict[str, Spec] = {}
    for prod in node.produces:
        if prod.spec and prod.spec not in out:
            out[prod.spec] = load_spec(root, prod.spec)
    return out


def _safe_name(*parts: str) -> str:
    raw = "__".join(parts)
    return "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in raw)


def _submit_tool_schema(kind: str) -> dict:
    source = ROOT / "harness/tools/mcp/submit/main.py"
    mod_name = f"_snapshot_submit_{kind}"
    spec = importlib.util.spec_from_file_location(mod_name, source)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {source}")
    module = importlib.util.module_from_spec(spec)
    os.environ["WORKFLOW_SUBMIT_KIND"] = kind
    spec.loader.exec_module(module)
    tools = asyncio.run(module.mcp.list_tools())
    submit = next(t for t in tools if t.name == "submit")
    schema = getattr(submit, "inputSchema", None) or getattr(submit, "input_schema", None)
    if schema is None:
        raise RuntimeError("submit tool has no input schema")
    return dict(schema)


def _binding_edges(root: Path, node: Node, agent: str, spec) -> list[str]:
    edges = [e.when for e in node.outgoing(agent) if e.when]
    if edges:
        return edges
    sid = spec.id
    if sid == "orchestrate":
        return list(ALL_ARTIFACT_OUTCOMES)
    if sid == "review-verdict":
        return list(ALL_VERDICT_OUTCOMES)
    if sid == "exec-handoff":
        return list(ALL_HANDOFF_OUTCOMES)
    return edges


def _write_spec_bindings(root: Path, out_dir: Path) -> list[str]:
    """Normalized spec_binding.json under ``spec_binding/`` (not top-level; §5.2)."""
    bind_dir = out_dir / "spec_binding"
    bind_dir.mkdir(parents=True, exist_ok=True)
    written: list[str] = []
    for wf_id in _workflow_ids(root):
        _, nodes = _load_all_nodes(root, wf_id)
        for node in nodes:
            for agent in sorted(node.agents):
                spec = node.spec_binding(root, agent)
                edges = _binding_edges(root, node, agent, spec)
                binding = compile_binding(spec, edges, root=root)
                base = _safe_name(wf_id, node.id, agent, "attempt1")
                rel_name = f"spec_binding/{base}.json"
                body = binding.to_dict()
                body["agent"] = agent
                body["node_id"] = node.id
                body["workflow_id"] = wf_id
                (bind_dir / f"{base}.json").write_text(_canonical_json(body), encoding="utf-8")
                written.append(rel_name)
    return written


def _normalize_submit_schema(raw: dict) -> dict:
    """Drop description-only drift; keep structural constraints."""
    if "description" in raw:
        raw = {k: v for k, v in raw.items() if k != "description"}
    props = raw.get("properties")
    if isinstance(props, dict):
        raw["properties"] = {k: _normalize_submit_schema(v) if isinstance(v, dict) else v for k, v in props.items()}
    return raw


def _write_snapshot_set(root: Path, out_dir: Path, *, rewrite_manifest: bool) -> dict[str, str]:
    wf_config.ENV_FILE = SNAPSHOT_WS / "harness-test.env"
    hashes: dict[str, str] = {}
    files_written: list[str] = []

    for wf_id in _workflow_ids(root):
        ws = _clone_snapshot_workspace(wf_id)
        try:
            injector = Injector(root, workspace=ws)
            _, nodes = _load_all_nodes(root, wf_id)
            for node in nodes:
                _prepare_workspace(ws, node)
                specs = _specs_for_node(root, node)
                for agent in sorted(node.agents):
                    base = _safe_name(wf_id, node.id, agent, "attempt1")
                    system_path = out_dir / f"{base}__system.txt"
                    user_path = out_dir / f"{base}__user.txt"
                    system_text = injector.system(node, agent)
                    user_text = injector(node, agent, 1, None, specs)
                    system_path.write_text(system_text, encoding="utf-8")
                    user_path.write_text(user_text, encoding="utf-8")
                    files_written.extend([system_path.name, user_path.name])
        finally:
            shutil.rmtree(ws, ignore_errors=True)

    for kind in ("artifact", "verdict"):
        env_kind = "artifact" if kind == "artifact" else "verdict"
        schema = _normalize_submit_schema(_submit_tool_schema(env_kind))
        path = out_dir / f"submit_schema_{kind}.json"
        path.write_text(_canonical_json(schema), encoding="utf-8")
        files_written.append(path.name)

    _write_spec_bindings(root, out_dir)

    if rewrite_manifest:
        manifest = {
            "head": HEAD_COMMIT,
            "workflow_count": len(_workflow_ids(root)),
            "files": sorted(set(files_written)),
        }
        (out_dir / MANIFEST).write_text(_canonical_json(manifest), encoding="utf-8")
        files_written.append(MANIFEST)

    import hashlib

    for name in sorted(set(files_written)):
        path = out_dir / name
        hashes[name] = hashlib.sha256(path.read_bytes()).hexdigest()
    return hashes


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", type=Path, default=DEFAULT_OUT, help="snapshot output directory")
    p.add_argument("--check", action="store_true", help="exit 1 if output differs from on-disk snapshot")
    args = p.parse_args(argv)
    out_dir: Path = args.out
    out_dir.mkdir(parents=True, exist_ok=True)
    _write_snapshot_set(ROOT, out_dir, rewrite_manifest=True)
    if args.check and DEFAULT_OUT.is_dir():
        import hashlib
        import filecmp

        existing = {f.name for f in DEFAULT_OUT.iterdir() if f.is_file()}
        new = {f.name for f in out_dir.iterdir() if f.is_file()}
        if existing != new:
            print(f"snapshot file set mismatch: {existing ^ new}", file=sys.stderr)
            return 1
        for name in sorted(existing):
            if not filecmp.cmp(DEFAULT_OUT / name, out_dir / name, shallow=False):
                a = hashlib.sha256((DEFAULT_OUT / name).read_bytes()).hexdigest()
                b = hashlib.sha256((out_dir / name).read_bytes()).hexdigest()
                print(f"snapshot drift in {name}: {a} vs {b}", file=sys.stderr)
                return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())