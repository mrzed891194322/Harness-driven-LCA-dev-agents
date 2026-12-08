---
name: bom-claims-check
description: 只读核对 BOM claims 与题面清单；告警仅为线索，不删改 claims。
---

# BOM claims 只读核对

需要核对 `claims.json` 时调用 MCP 工具 `mcp__bom_claims_check__check_claims`。

- 传入题面对象×指标清单：`checklist=[...]`
- 需要同值组线索时加 `numeric_duplicates=true`
- 工具只给 warnings，不改文件、不拦交卷；按原文与题面自行裁定

本技能由 Claude plugin `bom-claims-check` 注入；宿主工具 id 保持 `mcp__bom_claims_check__*`（不以 Claude 的 `mcp__plugin_...` 前缀进 pi）。
