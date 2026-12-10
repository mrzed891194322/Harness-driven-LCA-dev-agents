# 从入口找到实现

| 用户看见的行为 | 源码入口与下一跳 |
| --- | --- |
| 状态、计划、运行、结果、装配 | `src/frontend/web/app/{status,plan,runs,results,harness}/` → `src/backend/api/app.py` |
| 保存计划、上传资料 | `src/backend/services/plan_form.py` → `workspace/artifacts/plan/{main_plan,revise_plan}.yaml`、`harness/knowledge/{inputs,uploads/{bom,lci}}` |
| 启动编排、排队和节点内返工 | `src/backend/workflow/service.py` → `runner.py` → `node_graph.py` |
| 实际提示词、启动权限 | 同目录 `inject.py`、`access.py`、`pi_driver.py` |
| 消息、交付与业务产物检查 | `harness/tools/harness_control/` 和 `harness/tools/shared/spec_runtime/` |
| Node 工具执行与回合边界 | `src/backend/pi_client/process.py` → `.local/run/pi-runtime.sock`（协议 v2）→ `src/pi-runtime/src/session_host.ts`；路径、熔断、提交边界和参数处理分别在 `path_guard.ts`、`settle_guard.ts`、`submit_boundary.ts`、`arg_coerce.ts` |
