"""Read-only view of a run's outputs for the results page (v5)."""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path
from typing import Any

from backend.workflow import layout

# 最终交付：仅 BOM / LCI(mapping) / 报告。其余产物与 runs 过程文件归工作记录。
_FINAL_ARTIFACT_PREFIXES = ("bom/", "mapping/", "report/", "LCI/")
_FINAL_ARTIFACT_NAMES = {
    "extracted-bom.json",
    "extracted-bom.md",
    "lca_report.md",
    "human_readable_mapping.md",
}


def _is_final_deliverable(rel_posix: str) -> bool:
    """``rel_posix`` is relative to workspace/artifacts/."""
    if any(rel_posix == p.rstrip("/") or rel_posix.startswith(p) for p in _FINAL_ARTIFACT_PREFIXES):
        return True
    name = rel_posix.rsplit("/", 1)[-1]
    return name in _FINAL_ARTIFACT_NAMES


class Results:
    def __init__(self, project_root: Path) -> None:
        self.project_root = project_root.resolve()
        self.workspace_root = self.project_root / layout.WORKSPACE

    def results(self) -> dict[str, Any]:
        manifest_file = self.project_root / layout.RUN_META / "manifest.json"
        try:
            manifest = {"status": "idle"}
            if _public_file(self.workspace_root, manifest_file):
                manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            manifest = {"status": "idle"}
        return {
            "manifest": manifest,
            "handoffs": _node_verdicts(self.workspace_root / "runs", manifest),
            "artifacts": _list_workspace_artifacts(self.workspace_root),
            "records": _list_run_level_files(self.workspace_root),
        }

    def read_result_file(self, relative: str) -> dict[str, Any]:
        """Read one workspace output or record. Paths stay inside those folders."""
        rel = _result_file_relative(relative)
        path = (self.project_root / rel).resolve()
        _result_file_relative(path.relative_to(self.project_root.resolve()).as_posix())
        if not path.is_file():
            raise FileNotFoundError(rel)
        if _contains_private_prompt(self.workspace_root, path):
            raise ValueError("不能读取含有中间结果的会话注入记录")
        size = path.stat().st_size
        if size > _MAX_RESULT_BYTES:
            return {"path": rel, "kind": "too-large", "size": size, "text": ""}
        text = path.read_text(encoding="utf-8", errors="replace")
        kind = "text"
        if path.suffix.lower() == ".md":
            kind = "markdown"
        elif path.suffix.lower() == ".json":
            kind = "json"
            try:
                text = json.dumps(json.loads(text), ensure_ascii=False, indent=2)
            except json.JSONDecodeError:
                kind = "text"
        return {"path": rel, "kind": kind, "size": size, "text": text}

    def archive_outputs(self) -> bytes:
        """Zip every deliverable under workspace/artifacts."""
        root = self.workspace_root / "artifacts"
        buffer = io.BytesIO()
        count = 0
        with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            if root.is_dir():
                for path in sorted(root.rglob("*")):
                    if not path.is_file() or path.name == "README.md" or path.name.startswith("."):
                        continue
                    if not _public_file(self.workspace_root, path) or not path.resolve().is_relative_to(root):
                        continue
                    relative = path.relative_to(root)
                    archive.write(path, f"artifacts/{relative.as_posix()}")
                    count += 1
        if count == 0:
            raise FileNotFoundError("还没有产出")
        return buffer.getvalue()


def _contains_private_prompt(workspace: Path, path: Path) -> bool:
    parts = path.relative_to(workspace).parts
    if parts[:3] != ("runs", "_run", "sessions") or path.name not in ("injection.json", "injection.md"):
        return False
    # Audit mirrors contain the actual user prompt. Match the serialized section
    # boundary as well as its Markdown rendering, including pre-existing mirrors.
    with path.open("rb") as stream:
        if path.suffix == ".md":
            return any(line.rstrip(b"\r\n") == b"<result>" for line in stream)
        return any(b"<result>\\n" in line for line in stream)


def _public_file(workspace: Path, path: Path) -> bool:
    try:
        for candidate in (path, path.resolve()):
            rel = candidate.relative_to(workspace)
            _result_file_relative(f"workspace/{rel.as_posix()}")
    except (ValueError, RuntimeError):
        return False
    try:
        return not _contains_private_prompt(workspace, path.resolve())
    except OSError:
        return False


def _list_deliverable_artifacts(root: Path) -> list[dict[str, Any]]:
    if not root.is_dir():
        return []
    base = root.resolve()
    items: list[dict[str, Any]] = []
    for path in sorted(base.rglob("*")):
        if not path.is_file() or path.name == "README.md" or path.name.startswith("."):
            continue
        if not _public_file(root.parent, path):
            continue
        try:
            relative = path.resolve().relative_to(base)
        except ValueError:
            continue
        rel = relative.as_posix()
        if rel.startswith("plan/"):
            continue  # plan inputs (main_plan.md, revise_plan.md) are not deliverables
        items.append(
            {
                "path": f"workspace/artifacts/{rel}",
                "size": path.stat().st_size,
                "count": 1,
                # revise-lca rev files (<name>.rev<N>.<ext>) list next to the originals (I-45).
                # Only BOM / LCI(mapping) / report are 最终交付; other artifact files → work.
                "category": "deliverable" if _is_final_deliverable(rel) else "work",
            }
        )
    return items


def _node_verdicts(runs_root: Path, manifest: dict[str, Any]) -> list[dict[str, Any]]:
    """Per-node message rows (old 'handoffs' shape) from runs/<workflow>/<node>/messages/*.json (v6 §5.3)."""
    workflow = str(manifest.get("workflow") or "")
    wf_root = runs_root / workflow if workflow else None
    if wf_root is None or not wf_root.is_dir():
        return []
    order = [str(n.get("key") or n.get("id") or n.get("node")) for n in manifest.get("nodes") or [] if isinstance(n, dict)]
    dirs = [d.name for d in wf_root.iterdir() if d.is_dir() and not d.is_symlink() and not d.name.startswith(".")]
    dirs.sort(key=lambda name: (order.index(name) if name in order else len(order), name))
    rows: list[dict[str, Any]] = []
    for node in dirs:
        status_path = wf_root / node / "status.json"
        node_status = _read_json(status_path) if _public_file(runs_root.parent, status_path) else {}
        folder = wf_root / node / "messages"
        for path in sorted(folder.glob("*.json")) if folder.is_dir() else []:
            if not _public_file(runs_root.parent, path):
                continue
            data = _read_json(path)
            rows.append({"name": f"runs/{workflow}/{node}/messages/{path.name}", "node": node,
                         "agent": str(data.get("from") or ""), "to": str(data.get("to") or ""),
                         "attempt": int(data.get("seq") or 0),
                         "status": str((data.get("verdict") or {}).get("decision") or data.get("intent") or ""),
                         "status_reason": str(data.get("reason") or data.get("body") or "")[:200],
                         "node_status": str(node_status.get("status") or "")})
    return rows


def _read_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _list_run_attempt_artifacts(runs_root: Path) -> list[dict[str, Any]]:
    if not runs_root.is_dir():
        return []
    base = runs_root.resolve()
    items: list[dict[str, Any]] = []
    grouped: dict[str, dict[str, int]] = {}
    for path in sorted(base.rglob("*")):
        if not path.is_file() or path.name == "README.md" or path.name.startswith("."):
            continue
        if not _public_file(runs_root.parent, path):
            continue
        try:
            relative = path.resolve().relative_to(base)
        except ValueError:
            continue
        if relative.parts and relative.parts[0] == "_run":
            continue
        if len(relative.parts) >= 2 and relative.parts[1] == "results":
            continue
        parts = relative.parts
        if path.name == "raw.json" and "raw" in parts:
            attempt_key = Path(*parts[: parts.index("raw")]).as_posix()
            key = f"workspace/runs/{attempt_key}"
            bucket = grouped.setdefault(key, {"size": 0, "count": 0})
            bucket["size"] += path.stat().st_size
            bucket["count"] += 1
            continue
        items.append(
            {
                "path": f"workspace/runs/{relative.as_posix()}",
                "size": path.stat().st_size,
                "count": 1,
                "category": "work",  # per-node process files → 工作记录
            }
        )
    for path, bucket in sorted(grouped.items()):
        items.append({"path": path, "size": bucket["size"], "count": bucket["count"], "category": "work"})
    return items


def _list_workspace_artifacts(workspace_root: Path) -> list[dict[str, Any]]:
    return _list_deliverable_artifacts(workspace_root / "artifacts") + _list_run_attempt_artifacts(
        workspace_root / "runs"
    )


def _list_run_level_files(workspace_root: Path) -> list[dict[str, Any]]:
    """Files under workspace/runs/_run."""
    root = workspace_root / "runs" / "_run"
    if not root.is_dir():
        return []
    items: list[dict[str, Any]] = []
    base = root.resolve()
    prefix = "workspace/runs/_run"
    for path in sorted(base.rglob("*")):
        if not path.is_file() or path.name == "README.md" or path.name.startswith("."):
            continue
        if not _public_file(workspace_root, path):
            continue
        try:
            relative = path.resolve().relative_to(base)
        except ValueError:
            continue
        if relative.parts and relative.parts[0] == "handoffs":
            continue
        items.append(
            {
                "path": f"{prefix}/{relative.as_posix()}",
                "size": path.stat().st_size,
                "count": 1,
                "category": "work",
            }
        )
    return items


_RESULT_PREFIXES = (
    "workspace/runs/_run/",
    "workspace/artifacts/",
    "workspace/runs/",
)
_MAX_RESULT_BYTES = 512_000


def _result_file_relative(relative: str) -> str:
    rel = relative.replace("\\", "/").strip().lstrip("/")
    parts = [part for part in rel.split("/") if part and part != "."]
    if any(part == ".." for part in parts):
        raise ValueError("非法路径")
    rel = "/".join(parts)
    if ("_results" in parts or
            (len(parts) >= 4 and parts[:2] == ["workspace", "runs"] and parts[2] != "_run" and parts[3] == "results")):
        raise ValueError("不能读取 _results 中间结果")
    if not rel.startswith(_RESULT_PREFIXES):
        raise ValueError("只能读取 workspace 中的产物或记录")
    return rel
