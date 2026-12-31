"""Project endpoints shared by the web panel and the offline test client."""

from __future__ import annotations

import hashlib
import json
import shutil
import uuid
from io import BytesIO
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import FileResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field

from . import annotations, revision
from .activity import read_activity
from .definitions import Catalog
from .planning import Plan, preview, resolve, source_for
from .runner import Runner
from .storage import Project, atomic_json, load_json, safe_id


class RequestErrorRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def run(request):
            try:
                return await handler(request)
            except FileNotFoundError as exc:
                raise HTTPException(404, "所选资料、项目文件或版本不存在") from exc
            except ValueError as exc:
                raise HTTPException(400, str(exc)[:1200]) from exc

        return run


class Annotation(BaseModel):
    note: str = Field(strict=True)


class ProjectName(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    name: str = Field(default="", max_length=100)


class Supplement(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    notes: str = ""
    source_ids: list[str] = []


class Revision(BaseModel):
    data: dict
    revision: int = Field(ge=0, strict=True)


class Prompt(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    text: str = Field(min_length=1)


def _project_file(p: Project) -> Path:
    return p.path / "project.json"


def read_project_name(p: Project) -> str:
    path = _project_file(p)
    if not path.is_file() or path.is_symlink():
        return ""
    try:
        data = load_json(path)
    except (OSError, ValueError, TypeError):
        return ""
    name = data.get("name") if isinstance(data, dict) else ""
    return name.strip() if isinstance(name, str) else ""


def write_project_name(p: Project, name: str) -> str:
    cleaned = name.strip()
    if len(cleaned) > 100 or any(ch in cleaned for ch in "\r\n\t"):
        raise ValueError("项目名称无效")
    atomic_json(_project_file(p), {"name": cleaned})
    return cleaned


def _archive(p, key, version):
    data = p.version(key, version)
    manifest = next((m for m in p.history(key) if m["version"] == version), None)
    if not manifest:
        raise FileNotFoundError
    result = BytesIO()
    with ZipFile(result, "w", ZIP_DEFLATED) as z:
        # Use the same serialisation as the content whose digest was sealed.
        for name, obj in [(f"{key}.json", data), ("manifest.json", manifest)]:
            z.writestr(name, json.dumps(obj, ensure_ascii=False, indent=2) + "\n")
    return Response(
        result.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="lca-version.zip"'},
    )


def router(root: Path, *, driver=None):
    root = root.resolve()
    api = APIRouter(prefix="/api/lca", route_class=RequestErrorRoute)
    prompts = root / ".local/prompts"

    def runner(pid):
        return Runner(root, pid, driver=driver)

    @api.get("/catalog")
    def catalog():
        projects = [
            p.name
            for p in sorted((root / ".local/projects").glob("*"))
            if p.is_dir() and not p.is_symlink() and not p.name.startswith(".")
        ]
        names = {}
        for pid in projects:
            try:
                name = read_project_name(Project(root, pid))
            except ValueError:
                continue
            if name:
                names[pid] = name
        return {**Catalog(root).public(), "projects": projects, "project_names": names}

    @api.get("/prompts")
    def all_prompts():
        if prompts.resolve() != prompts:
            raise ValueError("提示目录无效")
        saved = [
            load_json(f) for f in sorted(prompts.glob("*.json")) if not f.is_symlink()
        ]
        return {"prompts": {x["name"]: x["text"] for x in saved}}

    @api.post("/prompts")
    def add_prompt(body: Prompt):
        if prompts.resolve() != prompts:
            raise ValueError("提示目录无效")
        atomic_json(
            prompts / (hashlib.sha256(body.name.encode()).hexdigest() + ".json"),
            body.model_dump(),
        )
        return all_prompts()

    @api.get("/projects/{pid}")
    def project(pid: str):
        r = runner(pid)
        p = r.p
        sources = [
            item for item in annotations.uploaded(p) if not revision.is_generated(item)
        ]
        state = r.status()
        keys = set(Catalog(root).schemas)
        # Retired output definitions must not hide previously accepted versions.
        for folder in p._file("history").glob("*"):
            if folder.is_dir() and not folder.is_symlink():
                try:
                    keys.add(safe_id(folder.name))
                except ValueError:
                    continue
        if state and state.get("key") and state["status"] != "committed":
            keys.add(safe_id(state["key"]))
        current = {}
        for k in keys:
            try:
                if state and state["status"] == "running" and state.get("key") == k:
                    current[k] = Project(root, pid, workspace=True).read(k)
                else:
                    current[k] = p.read(k)
            except FileNotFoundError:
                pass
        return {
            "project_id": pid,
            "name": read_project_name(p),
            "sources": sources,
            "current": current,
            "history": {k: p.history(k) for k in keys},
            "run": state,
        }

    @api.put("/projects/{pid}/name")
    def rename(pid: str, body: ProjectName):
        return {"project_id": pid, "name": write_project_name(Project(root, pid), body.name)}

    @api.post("/projects/{pid}/sources")
    async def upload(pid: str, request: Request, name: str, note: str = ""):
        # Original names are metadata only. A file, paste, table, or image is
        # bound by an opaque ID. No filename, extension or record-count gate.
        p = Project(root, pid)
        sid = "s-" + uuid.uuid4().hex[:16]
        folder = p.path / "sources" / sid
        if folder.resolve() != folder:
            raise ValueError("资料目录无效")
        folder.mkdir(mode=0o700, parents=True)
        try:
            hasher = hashlib.sha256()
            raw = folder / "raw"
            with raw.open("xb") as out:
                async for block in request.stream():
                    hasher.update(block)
                    out.write(block)
            raw.chmod(0o400)
            info = {
                "id": sid,
                "name": name,
                "note": note,
                "size": raw.stat().st_size,
                "sha256": hasher.hexdigest(),
            }
            with p._locked():
                atomic_json(folder / "info.json", info)
                if note.strip():
                    annotations.refresh_project(p)
            return info
        except BaseException:
            shutil.rmtree(folder, ignore_errors=True)
            raise

    @api.put("/projects/{pid}/sources/{sid}/note")
    def update_note(pid: str, sid: str, body: Annotation):
        return annotations.save(Project(root, pid), sid, body.note)

    @api.post("/projects/{pid}/preview")
    def plan_preview(pid: str, body: Plan):
        return preview(resolve(root, Project(root, pid), body))

    @api.post("/projects/{pid}/start")
    def start(pid: str, body: Plan):
        return runner(pid).launch(body)

    @api.get("/projects/{pid}/run")
    def state(pid: str):
        return runner(pid).status()

    @api.get("/projects/{pid}/runs/{run_id}/activity")
    def activity(pid: str, run_id: str, response: Response):
        folder = runner(pid)._run_path(run_id)
        if not folder.is_dir():
            raise FileNotFoundError
        response.headers["Cache-Control"] = "no-store"
        return read_activity(folder / "logs.jsonl", run_id)

    @api.post("/projects/{pid}/stop")
    def stop(pid: str):
        return runner(pid).stop()

    @api.post("/projects/{pid}/resume")
    def resume(pid: str, body: Supplement | None = None):
        return runner(pid).launch(**(body or Supplement()).model_dump())

    @api.put("/projects/{pid}/current/{key}")
    def edit(pid: str, key: str, body: Revision):
        r = runner(pid)
        with r._acquire():
            state = load_json(r.latest)
            if (
                state["status"] not in ("needs_attention", "paused", "waiting_input")
                or state.get("key") != key
            ):
                raise ValueError("只能编辑暂停中的当前工作稿")
            owner = f"{state['id']}--{state['index']}"
            return r.p.edit(
                safe_id(key),
                owner,
                body.revision,
                [{"op": "replace", "path": "", "value": body.data}],
                "user",
            )

    @api.get("/projects/{pid}/history/{key}/{version}")
    def saved(pid: str, key: str, version: str):
        return Project(root, pid).version(key, version)

    @api.get("/projects/{pid}/history/{key}/{version}/sources/{sid}")
    def original(pid: str, key: str, version: str, sid: str):
        p = Project(root, pid)
        parent = revision.parent_manifest(p, key, version)
        sources = parent["manifest"].get("metadata", {}).get("sources", [])
        record = next((s for s in sources if s.get("id") == sid), None)
        if not record:
            raise FileNotFoundError
        info = source_for(p, sid)
        if revision.generated(info) or info["sha256"] != record.get("sha256"):
            raise ValueError("该原件与所选版本不符，请核对项目档案。")
        name = Path(record["name"].replace("\\", "/")).name
        if name in ("", ".", "..") or not name.isprintable():
            name = sid
        return FileResponse(
            info["path"], filename=name, media_type="application/octet-stream",
            headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
        )

    @api.get("/projects/{pid}/history/{key}/{version}/archive")
    def archive(pid: str, key: str, version: str):
        return _archive(Project(root, pid), key, version)

    return api
