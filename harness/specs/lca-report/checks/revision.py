import re
from pathlib import PurePosixPath

from spec_runtime.api import Finding


def check(ctx):
    if ctx.rev == 0:
        return []
    revision = ctx.read_json("report_json").get("revision")
    if not revision:
        return [Finding("revision_missing", "block", "修订轮需要 revision")]
    if not revision["summary"].strip() or not revision["comment_matrix"] or not revision["prior_diff"]:
        return [Finding("revision_incomplete", "block", "修订摘要、意见落实矩阵或差异缺失")]
    issues = []
    for row in revision["prior_diff"]:
        for field in ("previous_raw", "current_raw"):
            rel = PurePosixPath(row[field])
            match = re.fullmatch(r"(?:report/)?raw(?:\.rev([1-9]\d*))?/(.+\.json)", row[field])
            location = rel if rel.parts[:1] == ("report",) else PurePosixPath("report") / rel
            path = ctx.artifacts_root.resolve() / location
            if match and ".." not in rel.parts and not rel.is_absolute() and path.resolve() == path:
                version = int(match[1] or 0)
                if (field == "current_raw" and version == ctx.rev) or (
                    field == "previous_raw" and version < ctx.rev
                ):
                    continue
            issues.append(Finding("revision_incomplete", "block", f"{field}: {rel}"))
    return issues
