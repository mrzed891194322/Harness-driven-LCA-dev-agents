import re
from pathlib import Path, PurePosixPath

from spec_runtime.api import Finding

_PREV = re.compile(
    r"^(?:(?:workspace/)?input/previous/)?(?:report/)?raw(?:\.rev([1-9]\d*))?/(.+\.json)$"
)
_CUR = re.compile(r"^(?:report/)?raw(?:\.rev([1-9]\d*))?/(.+\.json)$")


def _is_revision_round(ctx) -> bool:
    """revise-lca starts at rev 0; input/previous marks a revision round (R3)."""
    if ctx.rev > 0:
        return True
    ws = ctx.workspace
    return bool(ws and (Path(ws) / "input" / "previous").exists())


def _under(root: Path | None, path: Path) -> bool:
    if root is None:
        return False
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except (OSError, ValueError):
        return False


def _resolve(ctx, rel: str) -> Path | None:
    text = rel.replace("\\", "/").lstrip("/")
    if text.startswith("workspace/"):
        text = text[len("workspace/"):]
    ws = Path(ctx.workspace) if ctx.workspace else None
    art = ctx.artifacts_root
    if text.startswith("input/previous/"):
        return (ws / text) if ws else None
    if text.startswith("previous/"):
        return (ws / "input" / text) if ws else None
    location = PurePosixPath(text)
    if location.parts[:1] != ("report",):
        location = PurePosixPath("report") / location
    return (art / location) if art else None


def check(ctx):
    if not _is_revision_round(ctx):
        return []
    revision = ctx.read_json("report_json").get("revision")
    if not revision:
        return [Finding("revision_missing", "block", "修订轮需要 revision")]
    if not revision["summary"].strip() or not revision["comment_matrix"] or not revision["prior_diff"]:
        return [Finding("revision_incomplete", "block", "修订摘要、意见落实矩阵或差异缺失")]
    issues = []
    ws = Path(ctx.workspace).resolve() if ctx.workspace else None
    art = Path(ctx.artifacts_root).resolve() if ctx.artifacts_root else None
    for row in revision["prior_diff"]:
        for field in ("previous_raw", "current_raw"):
            raw = row[field]
            rel = PurePosixPath(raw)
            pattern = _PREV if field == "previous_raw" else _CUR
            match = pattern.fullmatch(raw.replace("\\", "/"))
            path = _resolve(ctx, raw)
            if (
                match
                and path is not None
                and ".." not in rel.parts
                and not rel.is_absolute()
                and (_under(ws, path) or _under(art, path))
            ):
                version = int(match[1] or 0)
                if field == "current_raw" and version == ctx.rev:
                    continue
                if field == "previous_raw" and (
                    "previous" in raw.replace("\\", "/") or version < ctx.rev or (ctx.rev == 0 and version == 0)
                ):
                    continue
            issues.append(Finding("revision_incomplete", "block", f"{field}: {rel}"))
    return issues
