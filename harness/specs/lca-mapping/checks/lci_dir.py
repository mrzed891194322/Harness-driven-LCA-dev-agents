"""检查本轮 LCI 目录的结构和 JSON 可读性。"""
import json

from spec_runtime.api import CheckContext, Finding


def check_lci_dir(ctx: CheckContext) -> list[Finding]:
    if ctx.escape:
        raise RuntimeError("escape_check_reads_files")
    name = f"LCI.rev{ctx.node.rev}" if ctx.node.rev else "LCI"
    folder = ctx.artifacts_root / "mapping" / name
    if not folder.is_dir() or folder.resolve() != folder:
        return [Finding("lci_dir_missing", "block", f"缺少本轮 LCI 目录：{name}")]
    files = sorted(path for path in folder.rglob("*") if path.is_file() and not path.is_symlink())
    if not files:
        return [Finding("lci_dir_empty", "block", f"{name} 无常规文件")]
    findings = []
    for path in files:
        if path.suffix == ".json":
            try:
                json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                findings.append(Finding("lci_json_invalid", "block", f"{path.relative_to(folder)}: {exc}"))
    return findings
