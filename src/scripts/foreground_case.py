"""Run a pinned foreground case through the local panel. Only --run starts Pi."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import time
import uuid
from pathlib import Path
from zipfile import BadZipFile, ZipFile

import httpx


def load_case(bundle: Path, case: str | None) -> tuple[dict, dict[str, bytes]] | None:
    """Read only the selected, checksummed plan and its evidence. Never extract."""
    with ZipFile(bundle) as archive:
        files = archive.namelist()
        if len(files) != len(set(files)):
            raise ValueError("ZIP 含重复名称。")
        manifest = json.loads(archive.read("cases.json"))
        if (
            not isinstance(manifest, dict)
            or not manifest
            or not all(re.fullmatch(r"[\w-]{1,48}", key) for key in manifest)
        ):
            raise ValueError("请核对 cases.json 中的案例编号。")
        if case is None:
            print("可选案例", *manifest)
            return None
        if case not in manifest:
            raise ValueError("案例编号不在此测试包中。")
        expected = manifest[case]
        if (
            not isinstance(expected, dict)
            or "plan.json" not in expected
            or len(expected) < 2
        ):
            raise ValueError("案例需要计划和至少一份输入资料。")
        plan = None
        docs = {}
        for rel, digest in expected.items():
            if rel != "plan.json" and not re.fullmatch(r"inputs/(?!\.)[^/\\]+", rel):
                raise ValueError("仅接受计划与 inputs/ 下的资料。")
            raw = archive.read(f"{case}/{rel}")
            if hashlib.sha256(raw).hexdigest() != digest:
                raise ValueError(f"{rel} 摘要与清单不符。")
            if rel == "plan.json":
                plan = json.loads(raw)
            else:
                docs[rel.removeprefix("inputs/")] = raw
    if (
        not isinstance(plan, dict)
        or not {"product", "basis"}
        <= plan.keys()
        <= {"product", "basis", "scope", "scenarios"}
        or not all(isinstance(value, str) for value in plan.values())
    ):
        raise ValueError("请核对前景清单计划字段。")
    return plan, docs


def submit(api, project: str, fields: dict, docs: dict[str, bytes], run: bool) -> int:
    path = f"/api/lca/projects/{project}"
    print(f"项目  {project}", flush=True)
    ids = []
    for name, data in docs.items():
        res = api.post(f"{path}/sources", params={"name": name}, content=data)
        ids.append(res.raise_for_status().json()["id"])
    plan = dict(
        workflow="foreground",
        mode="new",
        input_kind="sources",
        source_ids=ids,
        fields=fields,
    )
    preview = api.post(f"{path}/preview", json=plan).raise_for_status().json()
    for node in preview["nodes"]:
        print(f"节点  {node['id']}    交卷人  {node['delivery']['by']}")
        for role, agent in node["agents"].items():
            print(f"  {role}    {agent['model'] or '未配置模型'}")
    if not run:
        print("已预览，未启动模型。")
        return 0
    if not all(
        agent["model"] for node in preview["nodes"] for agent in node["agents"].values()
    ):
        raise ValueError("请先在面板设置默认模型。")
    state = (
        api.post(f"{path}/start", json={**plan, "token": preview["token"]})
        .raise_for_status()
        .json()
    )
    run_id = state["id"]
    print(
        f"运行  {run_id}\n日志  .local/projects/{project}/runs/{run_id}/logs.jsonl",
        flush=True,
    )
    while state["status"] == "running":
        time.sleep(2)
        state = api.get(f"{path}/run").raise_for_status().json()
        if state["id"] != run_id:
            raise ValueError("本项目已切换任务，请按原运行编号查阅日志。")
    print(state["status"], state.get("version", ""), state.get("reason", ""))
    return 0 if state["status"] == "committed" else 1


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("bundle", type=Path, help="保存在仓库之外的测试包 ZIP")
    parser.add_argument("--case", help="待运行的案例编号，省略时仅列出可用案例")
    parser.add_argument("--port", type=int, default=8800, help="本机 API 端口")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--preview", action="store_true", help="上传到本机并预览")
    mode.add_argument(
        "--run", action="store_true", help="上传、预览并调用本机配置的模型，可能计费"
    )
    args = parser.parse_args(argv)
    try:
        if not args.case and (args.preview or args.run):
            parser.error("请用 --case 选择一个案例。")
        selection = load_case(args.bundle, args.case)
        if selection is None:
            return 0
        fields, docs = selection
        print(json.dumps(fields, ensure_ascii=False, indent=2))
        for name, data in docs.items():
            print(name, hashlib.sha256(data).hexdigest())
        if not (args.preview or args.run):
            print("仅核对本地输入。--preview 上传并预览，--run 调用模型。")
            return 0
        if not 1 <= args.port <= 65535:
            raise ValueError("请指定有效的本机 API 端口。")
        project = f"case-{args.case.lower()}-{uuid.uuid4().hex[:12]}"
        with httpx.Client(
            base_url=f"http://127.0.0.1:{args.port}", trust_env=False, timeout=90
        ) as api:
            return submit(api, project, fields, docs, args.run)
    except httpx.HTTPStatusError as exc:
        parser.error(
            f"本机 API 返回 {exc.response.status_code}。{exc.response.text[:300]}"
        )
    except (
        OSError,
        BadZipFile,
        KeyError,
        RuntimeError,
        ValueError,
        httpx.HTTPError,
    ) as exc:
        parser.error(str(exc))
    except KeyboardInterrupt:
        print("已退出脚本。已发起的任务仍由面板管理。")
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
