# P5 决定：`{{submit_tool}}` 模板 token 延至 P7c

## 决定

P5 对六个 `.benchmark` 写者模板采取 **F2=A**：在模板中写入字面工具名 `mcp__submit__submit`，并加上 `spec: {from: produces}`（相对 HEAD 每文件恰好这两处）。不扩展 `config.template_vars()`，不在本阶段把规则或模板改为 `{{submit_tool}}`。

计划 §5.9 / P7c 才将 `layout.WORK_SERVER` 切到 `harness_work`，并把 `.benchmark` 中硬编码的 `mcp__submit__submit` 改为 `{{submit_tool}}`。该工作明确延后，P6 **不得**提前做开关翻转或工具改名。

## 范围

- 已改（P5 提交 `29baba3f`）：`.benchmark/bom` 的 `bom-extract-executor{,-02,-03,-04}.yaml`，以及 `.benchmark/lci` 的 `lci-mapping-executor-04.yaml`、`lci-triage-executor-04.yaml`。
- 未改：`.agents/skills/`（技能与 T1–T4 更名仍后置）；`config.template_vars()` 仍只有语言 / 项目类别等既有键。

## 局限

在 P7c 之前，模板与规则中的工具名保持字面 `mcp__submit__submit`。若评测技能正文仍写「不要调用 submit」，须在技能更新轮处理，不阻塞已验收的 P5 六模板兼容。
