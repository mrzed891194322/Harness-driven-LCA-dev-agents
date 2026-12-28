"""Run a pinned foreground case through the local panel. Only --run starts Pi."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import tempfile
import time
import uuid
from collections import Counter
from contextlib import contextmanager
from pathlib import Path
from zipfile import ZIP_DEFLATED, BadZipFile, ZipFile

import httpx

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from backend.lca.journal import scrub
from backend.lca.storage import safe_id


def _checked(path: Path) -> Path:
    if path.resolve() != path:
        raise ValueError("路径包含链接或越出指定目录。")
    return path


@contextmanager
def _reader(bundle: Path):
    if bundle.is_dir():
        base = bundle.resolve()

        def read(name: str):
            file = _checked(base / name)
            if not file.is_relative_to(base) or not file.is_file():
                raise ValueError("请核对本地文件。")
            return file.read_bytes()

        yield read
    else:
        with ZipFile(bundle) as archive:
            files = archive.namelist()
            if len(files) != len(set(files)):
                raise ValueError("ZIP 含重复名称。")
            yield archive.read


def load_case(bundle: Path, case: str | None) -> tuple[dict, dict[str, bytes]] | None:
    """Read only the selected, checksummed plan and its evidence. Never extract."""
    with _reader(bundle) as read:
        manifest = json.loads(read("cases.json"))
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
            raw = read(f"{case}/{rel}")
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


def _head() -> str | None:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "HEAD"],
            cwd=ROOT,
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=5,
        ).strip()
    except (OSError, subprocess.SubprocessError):
        return None


def _keep(data, keys):
    return {k: data[k] for k in keys.split() if k in data}


def _filtered(event: dict) -> dict:
    """Explicit metadata allowlist. Never export model turns, full patches or page text."""
    row = _keep(
        event,
        "seq time type project_id run_id workflow node agent status version archived restart_of "
        "turn_id call_id provider_call_id tool ok duration_ms provider model prompt_hash "
        "input_tokens output_tokens tool_calls tool_calls_ok sdk_retries error_kind "
        "to key revision digest schema_digests definition",
    )
    if event["type"] == "run_start":
        row["sources"] = [_keep(s, "id alias sha256") for s in event.get("sources", [])]
    args = event.get("args")
    if isinstance(args, dict):
        params = _keep(
            args,
            "source input index item_ids revision offset limit page layout region to verdict",
        )
        if isinstance(args.get("changes"), list):
            params["changes"] = [
                _keep(c, "op path") for c in args["changes"] if isinstance(c, dict)
            ]
        if isinstance(args.get("message"), str):
            params["message_chars"] = len(args["message"])
            params["has_word"] = any(c.isalnum() for c in args["message"])
        row["args"] = params
    if "result" in event:
        result = event["result"]
        if isinstance(result, list):
            result = next((p for p in result if isinstance(p, dict) and "ok" in p), {})
        if isinstance(result, dict):
            info = _keep(
                result,
                "ok valid accepted id alias source format supported page pages ref "
                "layout region region_ref offset total next_page next_offset has_images width height "
                "revision has_more to item_count item_ids error_count calculation_id places",
            )
            if isinstance(result.get("review"), dict):
                info["review"] = _keep(
                    result["review"], "actor revision digest verdict scope item_ids"
                )
            if isinstance(result.get("text"), str):
                info["text_chars"] = len(result["text"])
            if "warning" in result:
                info["warning_present"] = bool(result["warning"])
            if isinstance(result.get("hits"), list):
                info["hits"] = [
                    _keep(hit, "page offset ref")
                    for hit in result["hits"]
                    if isinstance(hit, dict)
                ]
            if isinstance(result.get("errors"), list):
                info["errors"] = [
                    _keep(e, "path code")
                    for e in result["errors"]
                    if isinstance(e, dict)
                ]
            if result.get("error"):
                message = str(result["error"])
                for marker, category in (
                    ("编号", "unknown_id"),
                    ("未绑定", "unknown_id"),
                    ("修订", "revision"),
                    ("stale revision", "revision"),
                    ("原值已记录", "observation_locked"),
                    ("region", "pdf_region"),
                    ("分母为零", "division_by_zero"),
                    ("跨量纲", "dimension"),
                    ("页码", "page"),
                    ("PDF", "pdf_read"),
                    ("读取当前", "read_first"),
                    ("说明过短", "incomplete_message"),
                ):
                    if marker in message:
                        info["failure_kind"] = category
                        break
                # Validator messages can echo inputs or local paths. Group repeats by digest.
                info["error_sha256"] = hashlib.sha256(
                    str(result["error"]).encode()
                ).hexdigest()
        else:
            text = str(result)
            info = {
                "chars": len(text),
                "truncated": text.startswith("Warning: truncated output"),
            }
            if "未声明图片输入能力" in text:
                info["failure_kind"] = "model_text_only"
            elif text.startswith("Validation failed for tool"):
                info["failure_kind"] = "invalid_arguments"
                info["validation_fields"] = re.findall(r"(?m)^  - ([\w.]+):", text)[:6]
        row["result"] = info
    return scrub(row)


def _accepted(project: Path, run_id: str, version: str) -> dict[str, bytes]:
    folder = project / "history" / "foreground" / safe_id(version)
    files = {
        name: _checked(folder / name).read_bytes()
        for name in ("manifest.json", "foreground.json")
    }
    receipt = json.loads(files["manifest.json"])
    if not (
        receipt["accepted"]
        and receipt["key"] == "foreground"
        and receipt["metadata"]["run"] == run_id
        and receipt["version"] == version
        and receipt["digest"] == hashlib.sha256(files["foreground.json"]).hexdigest()
    ):
        raise ValueError("正式成果与本次运行不匹配。")
    return files


def collect(project: str, run_id: str, *, invocation=None) -> Path:
    """Collect only the named local run, never current.json or the workspace."""
    local = ROOT / ".local"
    archive = local / "projects" / safe_id(project)
    folder = archive / "runs" / safe_id(run_id)
    journal = _checked(folder / "logs.jsonl")
    state_file = _checked(folder / "state.json")
    state = json.loads(state_file.read_bytes()) if state_file.exists() else {}
    if state and (state["id"] != run_id or state["status"] == "running"):
        raise ValueError("运行仍在进行或编号不符，请在任务结束后收集。")
    counts, calls, failures = Counter(), Counter(), Counter()
    models = {}
    report = {
        "project": project,
        "run_id": run_id,
        "invocation": invocation,
        "logs_filtered": True,
        "models": models,
        "events": counts,
        "calls_by_tool": calls,
        "failed_tools": failures,
    }
    target = _checked(local / "diagnostics" / f"{project}_{run_id}.zip")
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        path = Path(tmp) / "run.zip"
        with ZipFile(path, "w", compression=ZIP_DEFLATED) as z:
            with journal.open("rb") as source, z.open("logs.jsonl", "w") as stream:
                last = {}
                for line in source:
                    e = json.loads(line)
                    if (e["project_id"], e["run_id"], e["workflow"]) != (
                        project,
                        run_id,
                        "foreground",
                    ):
                        raise ValueError("日志不属于本次前景清单任务。")
                    kind = e["type"]
                    counts[kind] += 1
                    if kind == "model_start":
                        models[e["agent"]] = _keep(e, "provider model")
                    if kind == "tool_call":
                        calls[e["tool"]] += 1
                    if kind == "tool_result" and not e["ok"]:
                        failures[e["tool"]] += 1
                    last = _filtered(e)
                    stream.write((json.dumps(last) + "\n").encode())
            if last.get("type") == "run_end":
                report.update(_keep(last, "status version archived"))
            elif state.get("status") == "needs_attention":
                report["status"] = "needs_attention"
            else:
                raise ValueError("未找到运行结束记录，请确认任务已结束。")
            if report["status"] == "committed":
                for name, data in _accepted(archive, run_id, report["version"]).items():
                    z.writestr(name, data)
            z.writestr(
                "summary.json",
                json.dumps(scrub(report), ensure_ascii=False, indent=2) + "\n",
            )
            z.writestr(
                "observations.md",
                f"# {project} / {run_id}\n\n"
                "本包 logs.jsonl 是筛选副本。正式成果与回执可能含研究资料，分享前请核对。\n\n"
                "- 是否人工干预、重试或补料，发生在何时\n"
                "- 看不到的图、页、表，异常工具调用的 seq\n"
                "- 清单行 ID、交付值与单位、复算值、出处及问题说明\n"
                "- 未完成时请附脱敏后的终止原因和复现步骤\n",
            )
        path.chmod(0o600)
        path.replace(target)
    print(f"本机调试包  {target}，请检查研究数据后再内部分享。")
    return target


def submit(
    api,
    project: str,
    fields: dict,
    docs: dict[str, bytes],
    run: bool,
    *,
    invocation=None,
) -> int:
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
    if invocation:
        collect(project, run_id, invocation=invocation)
    return 0 if state["status"] == "committed" else 1


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument(
        "bundle", nargs="?", type=Path, help="仓库外的 ZIP 或含 cases.json 的目录"
    )
    parser.add_argument(
        "--collect",
        action="store_true",
        help="收集本机调试包，运行结束后执行或单独指定运行编号",
    )
    parser.add_argument("--project", help="已完成的项目 ID")
    parser.add_argument("--run-id", help="已完成的运行编号")
    parser.add_argument("--case", help="待运行的案例编号，省略时仅列出可用案例")
    parser.add_argument("--port", type=int, default=8800, help="本机 API 端口")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--preview", action="store_true", help="上传到本机并预览")
    mode.add_argument(
        "--run", action="store_true", help="上传、预览并调用本机配置的模型，可能计费"
    )
    args = parser.parse_args(argv)
    try:
        if args.collect and not args.run:
            if (
                not (args.project and args.run_id)
                or args.bundle
                or args.case
                or args.preview
            ):
                parser.error(
                    "单独收集请只指定 --collect --project 项目ID --run-id 运行编号。"
                )
            collect(args.project, args.run_id)
            return 0
        if args.project or args.run_id or not args.bundle:
            parser.error("请传入 ZIP 或目录。--project 和 --run-id 仅供单独收集。")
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
            invocation = None
            if args.collect:
                invocation = {
                    "client_commit": _head(),
                    "case": args.case,
                    "port": args.port,
                    "mode": "run",
                    "collect": True,
                    "bundle_kind": "directory" if args.bundle.is_dir() else "zip",
                }
            return submit(api, project, fields, docs, args.run, invocation=invocation)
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
