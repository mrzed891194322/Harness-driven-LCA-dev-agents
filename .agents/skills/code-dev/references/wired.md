# 用一次运行核对上下游

1. `PUT /api/plan` 保存表单。对照计划模板、保存文件和启动请求选择的编排，确认 full-lca / revise-lca 对应的计划名。
2. 工作流服务在进程内后台运行。runner 检查依赖并推进队列；node_graph 按星形路由（子 agent ↔ 编排者）推进，编排者 `deliver` 结束节点。按节点、revision、attempt 区分返工与新节点。
3. PiDriver 把本轮启动规格交给 pi-runtime。检查绑定工具、读写范围、交付槽位与 agent 是否一致。子 agent 通过 `mcp__harness_control__send` 回报，编排者 `mcp__harness_control__deliver` 交付（存档 `runs/<wf>/<node>/<agent>/attempt_N/submit.json`），宿主再验产物 checks、摘要与终态。
4. GUI 以 `GET /api/workflow/progress?after_seq=` 读取事件。按 seq 对照 `workspace/runs/_run/events.jsonl` 和同目录 `work-record.{md,json}`。核对结果页中路径和 revision 与本轮交付一致。
