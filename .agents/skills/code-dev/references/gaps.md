# 确认界面能力

`/harness` 通过 `harness_view.py` 展示已加载的工作流、规则、规格与工具，是只读巡检入口。用户要调整装配时，应修改对应仓库文件并检查加载，而不是在面板上寻找保存按钮。

`/plan` 通过 `PUT /api/plan` 保存模板与表单项。若点击保存后运行输入不符，依次核对请求、`plan_form.py` 落盘文件和单轮 injection。运行中实际工具和权限以当轮 SessionLaunchSpec 为准。
