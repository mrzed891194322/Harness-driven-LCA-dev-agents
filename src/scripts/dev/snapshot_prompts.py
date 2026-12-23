"""离线渲染 v6 工作流包每个 agent 的系统提示词与首轮用户消息，写入快照目录（harness-arch-v6 §4.3）。

用法：
  uv run --no-sync python src/scripts/dev/snapshot_prompts.py            # 重写 src/tests/snapshots/harness-v6
  uv run --no-sync python src/scripts/dev/snapshot_prompts.py --out /tmp/x --check   # 与入库快照逐字节比对

文件名：<workflow>__<node>__<agent>__attempt1__{system,user}.txt。子 agent 的首轮用户消息带一条固定的编排者
派工消息（编排者收到的首轮消息没有 <message>）。
"""
from __future__ import annotations

import argparse
import filecmp
import hashlib
import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / "src"), str(ROOT)]

from backend.workflow import config as wf_config  # noqa: E402
from backend.workflow.config import list_workflows, load_workflow  # noqa: E402
from backend.workflow.inject import Injector  # noqa: E402

SNAPSHOT_WS = ROOT / "src/tests/fixtures/snapshot_workspace"
DEFAULT_OUT = ROOT / "src/tests/snapshots/harness-v6"
MANIFEST = "manifest.json"


def _canonical_json(data: object) -> str:
    return json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2) + "\n"


def _workspace(tmp: Path) -> Path:
    ws = tmp / "workspace"
    shutil.copytree(SNAPSHOT_WS / "artifacts", ws / "artifacts")
    # D23/D24: plans live under input/plan for injection
    plan_src = ws / "artifacts/plan"
    plan_dst = ws / "input" / "plan"
    if plan_src.exists():
        plan_dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(plan_src), str(plan_dst))
    return ws


def _dispatch(node, agent: str) -> dict:
    files = [{"path": f"artifacts/{node.slot_path(s)}", "mode": "rw"} for s in node.agent(agent).writes]
    return {"seq": 1, "from": node.orchestrator, "to": agent, "intent": "dispatch", "for_spec": node.produces.spec,
            "body": "快照夹具派工：按交付说明完成你负责的部分。", "files": files}


def write_snapshots(root: Path, out_dir: Path) -> list[str]:
    wf_config.ENV_FILE = SNAPSHOT_WS / "harness-test.env"
    written: list[str] = []
    with tempfile.TemporaryDirectory(prefix="snapshot-ws-") as tmp:
        ws = _workspace(Path(tmp))
        injector = Injector(root, workspace=ws)
        # Official harness/workflows only; .benchmark eval packages are out of snapshot scope.
        for wid in list_workflows(root):
            if not (root / "harness/workflows" / wid / "workflow.yaml").is_file():
                continue
            wf, nodes = load_workflow(root, wid)
            by_id = {node.id: node for node in nodes}
            for node in nodes:
                for agent in node.all_agents:
                    base = f"{wid}__{node.id}__{agent}__attempt1"
                    context = {"inputs": {}, "redo_targets": wf.redo_targets(node, by_id)}
                    if agent != node.orchestrator:
                        context["message"] = _dispatch(node, agent)
                    system = injector.system(node, agent).replace(str(ws), "<workspace>").replace(str(root), "<repo>")
                    user = injector(node, agent, 1, None, {}, context)
                    user = user.replace(str(ws), "<workspace>").replace(str(root), "<repo>")
                    (out_dir / f"{base}__system.txt").write_text(system, encoding="utf-8")
                    (out_dir / f"{base}__user.txt").write_text(user, encoding="utf-8")
                    written += [f"{base}__system.txt", f"{base}__user.txt"]
    official = [w for w in list_workflows(root)
                if (root / "harness/workflows" / w / "workflow.yaml").is_file()]
    manifest = {"layout": "harness-v6", "workflows": official, "files": sorted(written)}
    (out_dir / MANIFEST).write_text(_canonical_json(manifest), encoding="utf-8")
    return sorted(written) + [MANIFEST]


def compare(a: Path, b: Path) -> list[str]:
    left = {f.name for f in a.iterdir() if f.is_file()}
    right = {f.name for f in b.iterdir() if f.is_file()}
    if left != right:
        return [f"snapshot file set mismatch: {sorted(left ^ right)}"]
    out = []
    for name in sorted(left):
        if not filecmp.cmp(a / name, b / name, shallow=False):
            ha, hb = (hashlib.sha256((d / name).read_bytes()).hexdigest()[:12] for d in (a, b))
            out.append(f"snapshot drift in {name}: {ha} vs {hb}")
    return out


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", type=Path, default=DEFAULT_OUT, help="snapshot output directory")
    p.add_argument("--check", action="store_true", help="exit 1 if --out differs from the committed snapshot")
    args = p.parse_args(argv)
    out_dir: Path = args.out
    if out_dir.exists() and out_dir.resolve() == DEFAULT_OUT.resolve() and not args.check:
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    write_snapshots(ROOT, out_dir)
    if args.check and out_dir.resolve() != DEFAULT_OUT.resolve():
        errors = compare(DEFAULT_OUT, out_dir)
        for e in errors:
            print(e, file=sys.stderr)
        return 1 if errors else 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
