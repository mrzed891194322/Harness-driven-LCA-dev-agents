# 保存计划和参考资料

`src/backend/services/plan_form.py` 从 `harness/plan-templates/*.yaml` 生成表单，通过计划 API 将模板和填报项写入 `workspace/artifacts/plan/main_plan.yaml` 或 `revise_plan.yaml`。修订工作流按 requires 使用原计划与修订要求。

通用 knowledge 资料在 `harness/knowledge/inputs/`，按需直读。BOM 与 LCI 上传进入 `harness/knowledge/uploads/{bom,lci}/`，开跑时分别复制到 workspace/artifacts 下的 `bom/references/`、`mapping/references/`。按资料类型选择入口，并核验本轮注入的路径。
