import re
from pathlib import Path

from spec_runtime.api import Finding


def _pointer_exists(doc, pointer):
    if pointer == "":
        return True
    if not pointer.startswith("/") or re.search(r"~(?![01])", pointer):
        return False
    for token in pointer[1:].split("/"):
        token = token.replace("~1", "/").replace("~0", "~")
        if isinstance(doc, dict) and token in doc:
            doc = doc[token]
        elif isinstance(doc, list) and re.fullmatch(r"0|[1-9][0-9]*", token) and int(token) < len(doc):
            doc = doc[int(token)]
        else:
            return False
    return True


def check(ctx):
    doc = ctx.read_json("report_json")
    root = ctx.artifacts_root.resolve()
    results = ctx.outputs["results"].root.resolve()
    raw = ctx.outputs["raw_dir"].root.resolve()
    verified = {}
    for evidence in doc["evidence"]:
        rel = Path(evidence["path"])
        if rel.is_absolute() or ".." in rel.parts:
            continue
        path = ctx.workspace / rel if rel.parts[:1] == ("artifacts",) else root / rel
        if path.resolve() != path or not path.is_file():
            continue
        if (evidence["kind"] == "results" and path == results) or (
            evidence["kind"] == "raw" and path.is_relative_to(raw)
        ):
            verified[evidence["id"]] = path
    issues = []
    for row in doc["provenance"]:
        if not _pointer_exists(doc, row["target"]):
            issues.append(Finding("provenance_pointer_invalid", "block", row["target"]))
        if row["class"] == "tool_backed" and not verified.keys() & set(row["evidence"]):
            issues.append(Finding("tool_backed_without_tool_evidence", "block", row["target"]))
    # A category total alone cannot support a process-level contribution claim.
    for row in doc["hotspots_and_contributions"]:
        has_breakdown = False
        for ev in doc["evidence"]:
            if ev["id"] in row["evidence"] and ev["kind"] == "raw" and ev["id"] in verified:
                rel = verified[ev["id"]].relative_to(raw).as_posix()
                if ctx.read_json("raw_dir", rel).get("process_contributions"):
                    has_breakdown = True
        if not has_breakdown:
            if row["provenance"] != "llm_inferred":
                issues.append(Finding("hotspot_wrong_provenance", "block", row["subject"]))
            if re.search(
                r"\d(?:[\d.,]*\d)?\s*[%％]|百分之[零一二三四五六七八九十百\d]",
                row["discussion"] + " " + row["subject"],
            ):
                issues.append(Finding("hotspot_unbacked_percentage", "block", row["subject"]))
    return issues
