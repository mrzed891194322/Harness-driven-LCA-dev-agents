"""Public types for harness spec check scripts (§3.6.1–3.6.2)."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Literal

Purpose = Literal["submit", "node_gate", "validate", "review_approve", "terminal"]
Mode = Literal["tool", "host"]
Severity = Literal["block", "warn"] | None


@dataclass(frozen=True)
class Finding:
    code: str
    severity: Severity
    msg: str
    path: str | None = None
    pointer: str | None = None


@dataclass
class GateResult:
    block_count: int
    items: list[Finding] = field(default_factory=list)
    digest: str = ""


@dataclass
class OutputReaders:
    """Read-only accessors for one resolved output slot."""

    root: Any  # Path — avoid pathlib import in type-only consumers
    slot: str
    disabled: bool = False
    _snapshots: dict[Any, tuple[int, int]] = field(default_factory=dict, repr=False)
    _mutated: list[str] = field(default_factory=list, repr=False)

    def _track(self, path) -> None:
        if self.disabled or not path.is_file():
            return
        st = path.stat()
        self._snapshots[path.resolve()] = (st.st_size, st.st_mtime_ns)

    def _check(self, path) -> None:
        if self.disabled or path.resolve() not in self._snapshots:
            return
        size, mtime = self._snapshots[path.resolve()]
        st = path.stat()
        if st.st_size != size or st.st_mtime_ns != mtime:
            self._mutated.append(str(path))

    def consume_mutations(self) -> list[Finding]:
        if not self._mutated:
            return []
        out = [
            Finding("input_mutated", "block", f"读取后文件被修改：{p}", path=p)
            for p in self._mutated
        ]
        self._mutated.clear()
        return out

    def read_text(self, rel: str = "") -> str:
        if self.disabled:
            raise RuntimeError("escape_check_reads_files")
        path = self.root / rel if rel else self.root
        self._track(path)
        text = path.read_text(encoding="utf-8")
        self._check(path)
        return text

    def read_bytes(self, rel: str = "") -> bytes:
        if self.disabled:
            raise RuntimeError("escape_check_reads_files")
        path = self.root / rel if rel else self.root
        self._track(path)
        data = path.read_bytes()
        self._check(path)
        return data

    def list_files(self) -> list[str]:
        if self.disabled:
            raise RuntimeError("escape_check_reads_files")
        if self.root.is_file():
            return [""]
        files = sorted(
            p.relative_to(self.root).as_posix()
            for p in self.root.rglob("*")
            if p.is_file()
        )
        for rel in files:
            self._track(self.root / rel)
        for rel in files:
            self._check(self.root / rel)
        return files


@dataclass
class ReviewView:
    status: str | None = None
    mode: str = "review"
    target_digest: str = ""
    approved_digest: str | None = None


@dataclass
class CheckContext:
    mode: Mode
    purpose: Purpose
    workspace: Any
    artifacts_root: Any
    node: Any
    spec: Any
    specs: dict[str, Any]
    outputs: dict[str, OutputReaders]
    params: dict[str, Any] = field(default_factory=dict)
    outcome: str | None = None
    submit: dict[str, Any] | None = None
    outputs_digest: str = ""
    escape: bool = False
    review_approve_fn: Callable[..., list[str]] | None = None
    pending_redo: dict[str, Any] | None = None
    review: ReviewView | None = None
    entered_from: dict[str, Any] | None = None
    repo_root: Path | None = None
    _gate_cache: dict[str, GateResult] = field(default_factory=dict, repr=False)

    def node_gate(self, purpose: Purpose = "node_gate") -> GateResult:
        if self.escape:
            raise RuntimeError("escape_check_reads_files")
        key = purpose
        if key in self._gate_cache:
            return self._gate_cache[key]
        from harness.tools.shared.spec_runtime.evaluate import node_gate as _ng

        result = _ng(
            self.workspace,
            self.node,
            self.specs,
            mode=self.mode,
            purpose=purpose,  # type: ignore[arg-type]
            review_approve_fn=self.review_approve_fn,
            repo_root=self.repo_root,
        )
        self._gate_cache[key] = result
        return result

    def read_json(self, slot: str, rel: str = "") -> Any:
        import json

        raw = self.outputs[slot].read_text(rel)
        return json.loads(raw)

    def read_yaml(self, slot: str, rel: str = "") -> Any:
        import yaml

        raw = self.outputs[slot].read_text(rel)
        return yaml.safe_load(raw)

    def sha256(self, slot: str, rel: str = "") -> str:
        import hashlib

        data = self.outputs[slot].read_bytes(rel)
        return hashlib.sha256(data).hexdigest()