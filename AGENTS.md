# 基于 Harness 的 LCA

用户通常从 Web 控制面板发起工作。项目档案保存在本机。仓库维护可复用定义、运行实现、通用试跑脚本和合成测试。先读与本次请求直接相关的入口。

| 任务 | 本仓库的说明 |
|---|---|
| 启停面板、设置、服务诊断 | [.agents/skills/proj-ops/SKILL.md](.agents/skills/proj-ops/SKILL.md) |
| 修改界面、HTTP、共享稿、运行器、Pi 或控制工具 | [.agents/skills/code-dev/SKILL.md](.agents/skills/code-dev/SKILL.md) |
| 把一句话、提示、论文中的做法等变成节点、Agent、Schema 或 MCP | [.agents/skills/harness-edit/SKILL.md](.agents/skills/harness-edit/SKILL.md) |

## 当前边界

- 一个节点目录定义一次任务。计划字段与成员放在 `node.yaml`，任务、模型、联系人和挂载操作放在 `agents/<id>.yaml`。全局共享提示放在 `harness/public/common.md`，节点提示放在各自的 `common.md`。工具按 `reader`、`schema`、`mapping`、`openlca`、`calculation`、`workflow` 分组，按操作授权，个人扩展保留服务名。新配置只通过 `tools` 授权，不按岗位名授予权限或推荐收件人。

- 每次选一个目标，直接读取所选资料并按本节点的 Schema 交付。个人文件不经过内置整理节点。旧成果 JSON 按资料上传，普通模式无标准输入。仅修订设计保留父版复制。不要依文件格式、数量或校验结果擅自调度其他节点。
- LangGraph 落实节点配置的联系人范围，由 Agent 决定下一步。多人可以共写主文件，每个节点只有一位授权交卷人。拒权只给一句提示，不猜操作名、不推荐接手人。自愿交接优先，角色耗尽时的有限回交按节点授权处理，不能代替正式提交。
- `deliver()` 检查并保存当前稿。拒收保留会话和数据，禁止自动派工、清空工作稿或据此推断研究结论错误。
- 每次运行前，宿主清空本项目专用的 `workspace/projects/<pid>/`，装入本次选定的资料和输入。协作和拒收重试都在本次运行内完成。结束后宿主把记录、检查点与成果回存 `.local/projects/<pid>/`。禁止清空整个 workspace、其他项目或长期档案。
- 「继续本次运行」也要重建该项目工作区。新运行编号对应独立会话，载入已回存工作稿和补充资料后从待处理节点入口执行。不要假设崩溃后可以恢复执行位置。
- 研究角色无文件路径权限。原件只用 `reader.read`，PDF 需附加 pdf 权限。主稿和已授权的回执用 `schema.read`，共享临时文件用 `workflow.shared_read`。详见[分组与授权](docs/architecture/MCP_TOOLS.md)。切勿让角色读 `.local/`、遍历仓库或直接改写文件。
- 调试时按运行编号查 `.local/projects/<pid>/runs/<run_id>/logs.jsonl`。界面最近 300 条事件只作预览。本机实测见[外部测试包说明](src/tests/cases/foreground/README.md)。论文、案例、答案、测试包和实验记录均留在仓库外。离线回归使用临时项目和合成数据。
- Git 只跟踪 [本机目录说明](.local/README.md)。不要提交用户资料、个人扩展、凭据、会话或运行结果。
- [文档索引](docs/README.md)包含操作、目录、协议与验证说明。仓库编辑说明由开发者使用，研究会话只接收获准的角色提示、资料和操作。

## 迭代与校验

- 开始前核对[开发待办](docs/ops/TODO.md)。验证通过后移除明确完成的任务，保留尚待实测的验收条件。长期原则不随一次试跑清除。
- Schema Editor 负责读稿、查结构、编辑和校验。全局提示说明研究目标，岗位职责和联系人约定各写一处。工具反馈尽量用一句话，处理方法随工具提供。节点按需登记 `harness/prompt/expert/` 中的专家方法。中间材料按需用 `shared_write` 写成临时文件，`send` 只发编号，收件人用 `shared_read` 读取。禁止自动转存或执行临时脚本。

- 保持一个活跃开发分支 `feat/lca-model`，逐轮提交和测试。较早的分支仅作历史对照。验证完成后再按研究者安排并入 `master`。
- 共用字段工具只读取当前 Schema 与授权工作稿。映射的供方和计量逻辑留在映射模块。新增规则需提供不同材料的有效例、缺证或冲突反例，并检查无关用量未被误拦。开发中不使用留出项目调试。

## 当前数据约定

- 节点使用自己的输出 Schema。可用 `x-lca-draft` 定义初稿，用 `x-lca-index` 和 `x-lca-id` 声明索引。不要按节点名分配权限或推断输入格式。
- 当前研究入口为 `foreground@5`、`model@1`、`impact_analysis@1`。旧映射和计算定义保留给历史项目。建模在同一稿内完成供方选择、工序连接、写库回读与基准求解。`build_model` 仅授予建模者，同时要求本机操作者确认工作副本。创建意图和回执须保留，写入异常禁止自动重试。

- 历史独立映射按 [mapping@4](harness/schemas/mapping.json) 交付。原件行用完整资料 ID 和位置引用，旧输入编号仅用于查阅历史。查证后有缺口可交 partial 或 no_data。历史 mapping@1、@2、@3 保持只读。只有通过本轮供方、计划指定的过程类型、计量、边界和计算检查的 ready 行进入 manifest.accounting。不得从 selected 或整稿 coverage 推断可计入量。面板可从已有项目的前景清单或建模正式版进入修订，不将修订请求改作新建。

- 前景清单按 [foreground@5](harness/schemas/foreground.json) 交卷。旧版 @1、@2、@3、@4 冻结供读取，修订另存新版。汇总和小计声明 `map_as`，逐级选择本行或其子项。`observation` 保留其他基准的原始流，和参数一样不直接映射。
- 保留原件读数 `trace.raw`、出处及独立修正 `trace.correction`。仅 `adopted` 才改用修正值。同行引用用 `observation`，跨行用 `item_id` 指向已知量，禁止循环引用。
- `calculation.evaluate` 支持直接算式、`values` 或 `inputs`，`convert` 换算同量纲单位。前景跨行直接传 `item_id`，未入稿的中间结果可只引 `calculation_id`。前景行采用回执时在 `derived` 记录中填写该 ID，照录公式与输入，核对[计算回执](docs/architecture/ARTIFACTS.md#计算回执)。手工推算保留公式和输入，可不填 ID。
- 图表小字用 `reader.read` 的 `region` 局部放大，引用 `region_ref`。工具按岗位授权，协作、交卷及送审由 Agent 决定。
- 主稿与输入的大结果按返回的 `next_offset` 续读，使用 `index` 或 `item_ids` 定位。禁止为读取超长结果开放临时目录。
- 挂载 `review` 只授权记录意见。复核绑定修订与摘要，是否邀请复核由 Agent 决定。用户诊断包用 `--collect` 生成，分享前核查成果内容。
