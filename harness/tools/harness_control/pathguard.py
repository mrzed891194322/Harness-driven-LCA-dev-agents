"""Filesystem policy for the host-bound work tools."""
from __future__ import annotations

import json
from pathlib import Path

from backend.workflow.revisions import split


def _resolve(path: Path) -> Path:
    if ".." in path.parts:
        raise ValueError("parent traversal")
    # Resolve an existing ancestor strictly, including dangling symlinks.
    if path.exists() or path.is_symlink():
        return path.resolve(strict=True)
    return _resolve(path.parent) / path.name


class PathGuard:
    def __init__(self, env, rev=0):
        base = Path(env["WORKFLOW_WORKSPACE_ROOT"])
        self.workspace = base.resolve(strict=True)
        self.repo = Path(env["WORKFLOW_REPO_ROOT"]).resolve(strict=True)
        self.artifacts = _resolve(Path(env["WORKFLOW_ARTIFACTS_ROOT"]))
        self.rev = rev

        def roots(key):
            return [base / p.removesuffix("/**") for p in json.loads(env[key])]

        def lexical(p):
            return self.workspace / p.relative_to(base) if p.is_relative_to(base) else p

        self._lexical = lexical
        self.grants = set()
        invalid = set()
        for p in roots("WORKFLOW_READ_GRANTS"):
            try:
                resolved = _resolve(p)
                if p.is_relative_to(base) and resolved == lexical(p):
                    self.grants.add(resolved)
                    continue
            except (ValueError, OSError, RuntimeError):
                pass
            invalid.add(p)

        def ordinary(key):
            return {_resolve(p) for p in roots(key) if p not in invalid}

        self.write = ordinary("WORKFLOW_WRITE_GLOBS")
        # D22 (O7): a glob ending in /** is a directory root; any other glob is one exact file.
        write_globs = json.loads(env["WORKFLOW_WRITE_GLOBS"])
        self.write_dirs = {_resolve(base / g.removesuffix("/**")) for g in write_globs if g.endswith("/**")}
        self.write_files = self.write - self.write_dirs
        self.read = ordinary("WORKFLOW_READ_GLOBS") | self.write
        self.deny_read = {lexical(p) for p in roots("WORKFLOW_DENIED_READ_GLOBS")}
        self.deny_write = {lexical(p) for p in roots("WORKFLOW_DENIED_WRITE_GLOBS")}
        self.deny_write |= {_resolve(p) for p in self.deny_write}
        self.deny_write.update((self.workspace / "tmp/pi-workflow", self.workspace / "runs",
                                self.repo / "harness/specs", self.workspace / "artifacts/plan"))

    def _readable(self, path: Path, browse: bool) -> bool:
        for denied in self.deny_read:
            pairs = zip(path.parts, denied.parts)
            if any(pattern != "*" and actual != pattern for actual, pattern in pairs):
                continue
            if len(path.parts) < len(denied.parts):
                if browse:
                    continue
                return False
            prefix = Path(*path.parts[:len(denied.parts)])
            if not any(path.is_relative_to(g) and g.is_relative_to(prefix) and
                       (g != prefix or "*" in denied.parts) for g in self.grants):
                return False
        return True

    def _can_access(self, path, *, browse):
        path = self.repo / path
        try:
            real = _resolve(path)
            return (any(real.is_relative_to(r) for r in self.read)
                    and self._readable(self._lexical(path), browse) and self._readable(real, browse))
        except (OSError, ValueError, RuntimeError):
            return False

    def can_read(self, path):
        return self._can_access(path, browse=False)

    def can_browse(self, path):
        return self._can_access(path, browse=True)

    def entries(self, path):
        if not self.can_browse(path):
            raise PermissionError(path)
        for entry in (self.repo / path).iterdir():
            if (self.can_browse(entry) if not entry.is_symlink() and entry.is_dir() else self.can_read(entry)):
                yield entry

    def write_target(self, path):
        path = self.repo / path
        target = _resolve(path)
        if target != self._lexical(path):
            raise PermissionError(f"redirected write target: {path}")
        if any(p.is_relative_to(r) for r in self.deny_write for p in (target, self._lexical(path))):
            raise PermissionError(path)
        # D22 (O7): file grants match exactly; directory grants cover their contents only.
        if not (target in self.write_files or target in self.write_dirs
                or any(r in target.parents for r in self.write_dirs)):
            raise PermissionError(path)
        if self.rev and target.is_relative_to(self.artifacts):
            parts = target.relative_to(self.artifacts).parts
            if len(parts) < 2 or split(parts[1])[1] != self.rev:
                raise PermissionError(f"revision {self.rev}: {path}")
        return target
