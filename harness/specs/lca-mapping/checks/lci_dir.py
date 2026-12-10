"""检查 LCI 目录的结构和 JSON 可读性（只看文件）。"""
import json

from spec_runtime.api import Finding, ProductCheckContext


def check_lci_dir(ctx: ProductCheckContext) -> list[Finding]:
    lci = ctx.outputs["lci_dir"]
    folder = lci.root
    if not folder.is_dir() or folder.resolve() != folder:
        return [Finding("lci_dir_missing", "block", f"缺少 LCI 目录：{folder.name}")]
    files = [rel for rel in lci.list_files() if not (folder / rel).is_symlink()]
    if not files:
        return [Finding("lci_dir_empty", "block", f"{folder.name} 无常规文件")]
    findings = []
    for rel in files:
        if rel.endswith(".json"):
            try:
                json.loads(lci.read_text(rel))
            except (OSError, ValueError) as exc:
                findings.append(Finding("lci_json_invalid", "block", f"{rel}: {exc}"))
    return findings
