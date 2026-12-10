"""Public types for product spec check scripts (harness-arch-v6 §7.2)."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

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
class ProductCheckContext:
    """What a product check may see: files only (harness-arch-v6 §7.2, I8, D22 O3).

    ``outputs`` / ``inputs`` are already resolved to their actual paths (rev included). ``rev`` is read from
    the ``.rev<N>`` suffix of the output paths. ``workspace`` / ``repo_root`` / ``knowledge`` only locate files.
    """

    outputs: dict[str, OutputReaders]
    inputs: dict[str, OutputReaders | None] = field(default_factory=dict)
    rev: int = 0
    workspace: Path | None = None
    repo_root: Path | None = None
    knowledge: Path | None = None
    params: dict[str, Any] = field(default_factory=dict)

    @property
    def artifacts_root(self) -> Path | None:
        return None if self.workspace is None else Path(self.workspace) / "artifacts"

    def _reader(self, slot: str) -> OutputReaders:
        if slot in self.outputs:
            return self.outputs[slot]
        reader = self.inputs.get(slot)
        if reader is None:
            raise KeyError(slot)
        return reader

    def read_json(self, slot: str, rel: str = "") -> Any:
        import json

        return json.loads(self._reader(slot).read_text(rel))

    def read_yaml(self, slot: str, rel: str = "") -> Any:
        import yaml

        return yaml.safe_load(self._reader(slot).read_text(rel))

    def sha256(self, slot: str, rel: str = "") -> str:
        import hashlib

        return hashlib.sha256(self._reader(slot).read_bytes(rel)).hexdigest()


# Attributes product checks must not touch (I8; lint_spec_checks enforces).
FORBIDDEN_CONTEXT_ATTRS = frozenset({
    "node", "spec", "specs", "outcome", "submit", "escape", "pending_redo", "review", "entered_from",
    "node_gate", "mode", "purpose", "outputs_digest",
})
