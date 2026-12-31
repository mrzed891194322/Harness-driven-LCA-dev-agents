"""Fixed working documents and immutable submissions for a single LCA project.

The owner is a host-issued node execution ID, not an agent ID. Multiple writers
within that execution can edit the same file, using the revision they last read.
The control server is responsible for authorising the actor and binding the key.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from threading import local
from typing import Any

import jsonpatch

type Document = dict[str, Any]
type Validator = Callable[[Document], list[Document]]
_held = local()
REVIEW_WARNING = (
    "复核后主稿已改，当前修订尚无复核记录。请再次送审，"
    "或用 deliver(unreviewed_reason=理由) 说明为何按未复核版本交卷。"
)


def safe_id(value: str) -> str:
    """One non-hidden path component. Applies to internal IDs, never raw data."""
    if (
        not isinstance(value, str)
        or not re.fullmatch(r"[\w-][\w.@-]*", value)
        or len(value.encode()) > 200
    ):
        raise ValueError(f"invalid id: {value!r}")
    return value


def _encode(value: Any) -> bytes:
    return (
        json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
    ).encode()


def _digest(data: Document) -> str:
    return hashlib.sha256(_encode(data)).hexdigest()


def lock_file(stream, *, wait: bool = True) -> None:
    """The caller retains the descriptor until the protected operation ends."""
    if os.name == "nt":
        import msvcrt

        stream.seek(0)
        try:
            msvcrt.locking(
                stream.fileno(), msvcrt.LK_LOCK if wait else msvcrt.LK_NBLCK, 1
            )
        except OSError as exc:
            raise BlockingIOError("project locked") from exc
    else:
        import fcntl

        fcntl.flock(stream, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))


def _sync_dir(path: Path) -> None:
    if os.name == "nt":
        return
    fd = os.open(path, os.O_DIRECTORY | os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def atomic_json(path: Path, value: Any) -> None:
    """Replace a file only after serialisation and a durable write succeeded."""
    payload = _encode(value)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
        _sync_dir(path.parent)
    finally:
        Path(name).unlink(missing_ok=True)


def load_json(path: Path) -> Any:
    return json.loads(path.read_bytes())


def _observations(doc: Document) -> dict:
    """Address existing source values by row, field and locator, not by list position."""
    readings = {}
    for row_id, row in _rows(doc).items():
        traces = row.get("trace")
        if not isinstance(traces, list):
            continue
        for trace in traces:
            # Drafts may be incomplete until validate(). Only protect recorded
            # values, leaving the author free to complete a partial observation.
            match trace:
                case {
                    "origin": "source",
                    "fields": [str(field)],
                    "ref": str(ref),
                    "raw": {"value": value} as raw,
                }:
                    unit = raw.get("unit")
                    if (
                        type(value) in (int, float)
                        and isinstance(unit, str)
                        and unit.strip()
                    ):
                        readings[row_id, field, ref] = (value, unit)
                        # Assigning the first ID to an old reading is allowed.
                        # Once assigned, its locator and row-local ID must stay paired.
                        if isinstance(evidence_id := trace.get("evidence_id"), str):
                            readings[row_id, field, ref, evidence_id] = (value, unit)
                    elif (
                        field != "quantity" and isinstance(value, str) and value.strip()
                    ):
                        readings[row_id, field, ref] = (value, unit)
    return readings


def _rows(
    doc: Document, schema: Document | None = None, *, unique: bool = False
) -> dict[str, Document]:
    if schema is not None:
        from .contracts import id_field, indexed_rows

        key = id_field(schema)
        rows = indexed_rows(doc, schema)
    else:
        # Historical documents and low-level storage callers may lack a schema.
        key = "id"
        data = doc.get("data")
        rows = data.get("items") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        return {}
    result = {
        r[key]: r for r in rows if isinstance(r, dict) and isinstance(r.get(key), str)
    }
    if unique and len(rows) != len(result):
        raise ValueError("请先确保每个条目的 ID 唯一。")
    return result


def _changes(
    before: Document, after: Document, schema: Document | None = None
) -> dict[str, list[str]]:
    a = _rows(before, schema) if before else {}
    b = _rows(after, schema)
    return {
        "added": sorted(b.keys() - a.keys()),
        "removed": sorted(a.keys() - b.keys()),
        "changed": sorted(k for k in a.keys() & b.keys() if a[k] != b[k]),
    }


def _now() -> str:
    return datetime.now(UTC).isoformat()


class Project:
    def __init__(self, root: Path, project_id: str, *, workspace: bool = False):
        self.workspace = workspace
        area = "workspace" if workspace else ".local"
        self.path = root.resolve() / area / "projects" / safe_id(project_id)
        if self.path.resolve() != self.path:
            raise ValueError("unsafe project directory")
        self.path.mkdir(mode=0o700, parents=True, exist_ok=True)

    def _file(self, relative: str) -> Path:
        path = self.path / relative
        if path.resolve() != path or not path.is_relative_to(self.path):
            raise ValueError("unsafe project path")
        return path

    @contextmanager
    def _locked(self) -> Iterator[None]:
        # The validator may read another immutable version of this project.
        held = _held.paths = getattr(_held, "paths", set())
        if self.path in held:
            yield
            return
        with self._file(".documents.lock").open("a+b") as lock:
            lock_file(lock)
            held.add(self.path)
            try:
                self._recover()
                yield
            finally:
                held.remove(self.path)

    def _recover(self) -> None:
        pending = self._file(".pending.json")
        if pending.exists():
            for name, value in load_json(pending).items():
                ledger = not self.workspace and name == "openLCA.json"
                if not ledger and name.split("/")[0] not in {
                    "current",
                    "inputs",
                    "states",
                    "records",
                    "history",
                }:
                    raise ValueError("invalid project transaction")
                atomic_json(self._file(name), value)
            pending.unlink()
            _sync_dir(self.path)

    def _commit(self, writes: Document) -> None:
        # A single redo record covers draft + revision + audit, or version +
        # manifest + receipt. Recovery completes the same transaction, never a
        # second version. Only the final write may publish a success receipt.
        for name in writes:
            self._file(name)
        atomic_json(self._file(".pending.json"), writes)
        self._recover()

    @staticmethod
    def _draft(key: str) -> str:
        if safe_id(key).startswith("input-"):
            return f"inputs/{safe_id(key[6:])}/foreground.json"
        return f"current/{key}.json"

    def _current(self, key: str) -> tuple[Document, Document]:
        data = load_json(self._file(self._draft(key)))
        state = load_json(self._file(f"states/{key}.json"))
        if state["digest"] != _digest(data):
            raise ValueError("working file changed outside edit interface")
        return data, state

    def start(
        self,
        key: str,
        owner: str,
        initial: Document | None,
        *,
        parent: str | None = None,
    ) -> None:
        """Begin once. A None initial hands off the converted file in place."""
        path = self._draft(key)
        start = f"records/{safe_id(owner)}/start.json"
        with self._locked():
            writes: Document = {}
            revision = 0
            if self.workspace:
                allocation = load_json(self._file(".run.json"))
                if owner.split("--", 1)[0] != allocation["run_id"]:
                    raise ValueError("过期的工作区执行标识")
                if key == allocation["output"]:
                    revision = allocation["revision"]
            if self._file(path).exists():
                prior, state = self._current(key)
                previous, revision = state["owner"], state["revision"]
                if previous == owner:
                    return
                receipt = self.receipt(previous)
                if initial is None:
                    if (
                        not receipt
                        or not receipt["checkpoint"]
                        or receipt["digest"] != state["digest"]
                    ):
                        raise ValueError("a verified conversion checkpoint is required")
                    parent = parent or state["parent"]
                elif receipt is None:
                    # A deliberate new start never destroys the unsubmitted draft.
                    writes[f"records/{previous}/checkpoint.json"] = prior
            elif initial is None:
                raise ValueError("missing conversion output")
            if self._file(start).exists():
                raise ValueError("obsolete execution owner")
            if parent:
                self.version(key, parent)
            if initial is not None:
                if not isinstance(initial, dict):
                    raise ValueError("initial document must be an object")
                writes[path] = initial
                revision += 1
                data = initial
            else:
                data = prior
            meta = dict(
                key=key,
                owner=owner,
                revision=revision,
                digest=_digest(data),
                parent=parent,
            )
            writes[f"states/{key}.json"] = meta
            # The original and per-edit patches preserve old values and provenance.
            writes[start] = {**meta, "created_at": _now(), "original": data}
            self._commit(writes)

    def read(self, key: str) -> Document:
        with self._locked():
            data, state = self._current(key)
            return {"data": data, "revision": state["revision"]}

    def owner(self, key: str) -> str:
        with self._locked():
            return self._current(key)[1]["owner"]

    def _editable(
        self, key: str, owner: str, revision: int
    ) -> tuple[Document, Document]:
        data, state = self._current(key)
        if state["owner"] != owner or self.receipt(owner):
            raise ValueError("execution no longer owns this working document")
        if type(revision) is not int or revision != state["revision"]:
            raise ValueError("stale revision: read current document again")
        return data, state

    def edit(
        self,
        key: str,
        owner: str,
        revision: int,
        changes: list[Document],
        actor: str = "user",
        *,
        skip_unchanged: bool = False,
        refresh_gaps: bool = False,
        edit_schema: Document | None = None,
        item_id: str | None = None,
        remove_id: str | None = None,
    ) -> Document:
        """Apply an all-or-nothing JSON Patch against the last seen revision."""
        if not isinstance(changes, list) or not changes:
            raise ValueError("changes must be a non-empty JSON Patch")
        for op in changes:
            if (
                not isinstance(op, dict)
                or op.get("op") not in ("add", "replace", "remove")
                or not isinstance(op.get("path"), str)
            ):
                raise ValueError("expected add, replace or remove with JSON pointer")
        with self._locked():
            data, state = self._editable(key, owner, revision)
            try:
                updated = jsonpatch.apply_patch(data, changes)
            except (
                jsonpatch.JsonPatchException,
                jsonpatch.JsonPointerException,
                TypeError,
                IndexError,
                KeyError,
                AssertionError,
            ) as e:
                raise ValueError(f"invalid patch: {e}") from e
            if not isinstance(updated, dict):
                raise ValueError("working document must remain an object")
            if edit_schema is not None:
                from .schema_fields import guard_edit

                guard_edit(
                    edit_schema,
                    data,
                    updated,
                    changes,
                    item_id=item_id,
                    remove_id=remove_id,
                )
                if data.get("type") == "model@1":
                    from .model_edit import guard_model

                    guard_model(data, updated, changes)
            if not refresh_gaps and "model@1" in (
                data.get("type"),
                updated.get("type"),
            ):
                if data.get("auto_gaps", ...) != updated.get("auto_gaps", ...):
                    raise ValueError("auto_gaps 由工具维护，补充说明请改 gaps。")
                if "auto_gaps" in updated and data.get("gaps") != updated.get("gaps"):
                    # A direct rewrite is a user-authored list, even if it repeats
                    # a previous automatic finding verbatim.
                    updated.pop("auto_gaps")
                    changes = [*changes, dict(op="remove", path="/auto_gaps")]
            if data.get("type") in ("mapping@4", "model@1"):
                from .mapping import check_receipt_placement

                check_receipt_placement(data, updated)
            if data.get("type") in ("foreground@3", "foreground@4", "foreground@5"):
                before = _observations(data)
                after = _observations(updated)
                if edit_schema is not None and any(
                    k[0] != remove_id for k in before.keys() - after.keys()
                ):
                    raise ValueError(
                        "已登记的原值与出处不能丢失，修正请另写 correction。"
                    )
                for key_ref, raw in after.items():
                    if key_ref in before and before[key_ref] != raw:
                        raise ValueError(
                            f"{key_ref[0]} 的 {key_ref[1]} 原值已记录。保留 raw，另写 correction。"
                        )
            if skip_unchanged and updated == data:
                return {"data": data, "revision": revision}
            state.update(revision=revision + 1, digest=_digest(updated))
            self._commit(
                {
                    self._draft(key): updated,
                    f"states/{key}.json": state,
                    f"records/{owner}/edits/{revision + 1}.json": {
                        **state,
                        "actor": actor,
                        "changes": changes,
                        "created_at": _now(),
                    },
                }
            )
            return {"data": updated, "revision": revision + 1}

    def review(
        self,
        key: str,
        owner: str,
        revision: int,
        actor: str,
        *,
        verdict: str,
        note: str,
        item_ids: list[str] | None = None,
        schema: Document | None = None,
    ) -> Document:
        """Record an observation on the exact draft, outside all editable JSON."""
        with self._locked():
            data, state = self._editable(key, owner, revision)
            if item_ids:
                rows = _rows(data, schema, unique=True)
                if not set(item_ids).issubset(rows):
                    raise ValueError("请先核对待复核的条目 ID。")
            record = {
                "actor": actor,
                "created_at": _now(),
                "revision": revision,
                "digest": state["digest"],
                "verdict": verdict,
                "note": note,
                "scope": "items" if item_ids else "document",
                "item_ids": item_ids or [],
            }
            relative = f"records/{safe_id(owner)}/reviews.json"
            target = self._file(relative)
            reviews = load_json(target) if target.exists() else []
            self._commit({relative: [*reviews, record]})
            return record

    def receipt(self, owner: str) -> Document | None:
        with self._locked():
            path = self._file(f"records/{safe_id(owner)}/receipt.json")
            return load_json(path) if path.exists() else None

    def reviews(self, owner: str) -> list[Document]:
        path = self._file(f"records/{safe_id(owner)}/reviews.json")
        return load_json(path) if path.exists() else []

    def checkpoint(self, owner: str) -> Document:
        with self._locked():
            data = load_json(self._file(f"records/{safe_id(owner)}/checkpoint.json"))
            receipt = self.receipt(owner)
            if receipt and receipt["digest"] != _digest(data):
                raise ValueError("checkpoint integrity error")
            return data

    def _versions(self, key: str) -> list[str]:
        root = self._file(f"history/{safe_id(key)}")
        names = [p.name for p in root.glob("v*") if re.fullmatch(r"v[1-9]\d*", p.name)]
        return sorted(names, key=lambda n: int(n[1:]), reverse=True)

    def history(self, key: str) -> list[Document]:
        """Only formally accepted versions, newest first."""
        with self._locked():
            return [
                load_json(self._file(f"history/{key}/{v}/manifest.json"))
                for v in self._versions(key)
            ]

    def version(self, key: str, version: str) -> Document:
        folder = f"history/{safe_id(key)}/{safe_id(version)}"
        with self._locked():
            manifest = load_json(self._file(f"{folder}/manifest.json"))
            data = load_json(self._file(f"{folder}/{key}.json"))
            if manifest["digest"] != _digest(data):
                raise ValueError("version integrity error")
            return data

    def deliver(
        self,
        key: str,
        owner: str,
        revision: int,
        validate: Validator,
        *,
        checkpoint: bool = False,
        metadata: Document | None = None,
        calculations: Document | None = None,
        mapping_export: Document | None = None,
        schema: Document | None = None,
        unreviewed_reason: str | None = None,
    ) -> Document:
        """Validate and seal the very same working bytes under the writer lock."""
        with self._locked():
            accepted = self.receipt(owner)
            if accepted:
                if accepted["key"] != key or accepted["checkpoint"] != checkpoint:
                    raise ValueError("receipt binding mismatch")
                return accepted
            data, state = self._editable(key, owner, revision)
            errors = validate(data)
            if errors:
                return {"accepted": False, "errors": errors}
            if _digest(data) != state["digest"]:
                raise ValueError("validator modified the document")
            base = self.version(key, state["parent"]) if state["parent"] else {}
            if checkpoint:
                version = f"cp-{owner}"
            elif self.workspace:
                version = load_json(self._file(".run.json"))["version"]
            else:
                versions = self._versions(key)
                version = f"v{int(versions[0][1:]) + 1 if versions else 1}"
            receipt = {
                **state,
                "accepted": True,
                "checkpoint": checkpoint,
                "version": version,
                "created_at": _now(),
                "changes": _changes(base, data, schema),
                "metadata": metadata or {},
            }
            if calculations:
                receipt["calculations"] = calculations
            if mapping_export:
                for field in (
                    "provider_receipts",
                    "accounting",
                    "mapping_warnings",
                    "build",
                    "systems",
                ):
                    if field in mapping_export:
                        receipt[field] = mapping_export[field]
            if reviews := self.reviews(owner):
                receipt["reviews"] = [
                    {
                        **entry,
                        "same_revision": entry["revision"] == revision
                        and entry["digest"] == state["digest"],
                    }
                    for entry in reviews
                ]
                if not any(r["same_revision"] for r in receipt["reviews"]):
                    if (
                        not isinstance(unreviewed_reason, str)
                        or len(unreviewed_reason) > 4000
                        or sum(c.isalnum() for c in unreviewed_reason) < 2
                    ):
                        return {
                            "accepted": False,
                            "errors": [
                                {
                                    "path": "",
                                    "code": "review_outdated",
                                    "message": REVIEW_WARNING,
                                }
                            ],
                        }
                    receipt["unreviewed_reason"] = unreviewed_reason.strip()
            if not checkpoint:
                from .receipt_references import attach_supporting

                attach_supporting(self, data, receipt)
            writes: Document = {}
            if checkpoint:
                writes[f"records/{owner}/checkpoint.json"] = data
            else:
                folder = f"history/{key}/{version}"
                writes[f"{folder}/{key}.json"] = data
                writes[f"{folder}/manifest.json"] = receipt
            writes[f"records/{owner}/receipt.json"] = receipt
            self._commit(writes)
            return receipt
