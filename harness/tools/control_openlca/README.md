# openlca 工具组与 control_openlca MCP

`main.py` 是连接 openLCA IPC 的 stdio 服务。在仓库根目录可用
`uv run python harness/tools/control_openlca/main.py` 启动。
`config.toml` 中 `[openlca]` 的 `ipc_host` 和 `ipc_port` 默认为
`127.0.0.1` 和 `8080`。环境变量 `OPENLCA_IPC_HOST` 与 `OPENLCA_IPC_PORT`
可覆盖设置。模型不能通过工具参数更改端点。

## 角色怎样使用查询

岗位在 `agents/<id>.yaml` 的 `tools` 下声明获准的操作，例如
`openlca: [health_check, query_descriptors]`。`harness.yaml` 的 `readonly_tools`
限定可选操作，Pi 只向角色开放已声明且获准的操作。查询角色没有本地导入目录或日志的读写权限。
建模节点默认给 `search` 分配下表前七项。

| 操作 | 用途 |
|---|---|
| `health_check` | 检查 IPC 响应，另核实活动库名称、版本和系统模型 |
| `query_descriptors` | 用名称片段检索实体，可按地区码精确过滤 |
| `query_descriptors_batch` | 批量检索实体，最多 50 个关键词 |
| `get_process_details` | 查询过程的地域、定量参考和项目归属 |
| `get_flow_providers` | 按流查找供应过程，可按地域过滤 |
| `validate_providers_batch` | 核对最多 200 个过程与流的组合，返回提供方单位 |
| `inspect_provider` | 只填过程编号即可核对唯一的定量参考，返回供方、流、单位、地区及本轮回执编号 |
| `get_model_graph` | 查看产品系统的节点、边和断链 |
| `inspect_system` | 按产品系统 UUID 核对参考交换、目标单位、图连接及输入参数，可附方法 UUID 查影响类别 |
| `solve_system` | 只读求解 LCI，可同时求 LCIA、目标的过程直接贡献与一个参数的低、高情景 |
| `read_system_result` | 按本轮回执编号分页读取明细 |

## 采用前如何核对

单次检索供方用 `query_descriptors(entity_type="Process", search="名称片段", location="地区码")`。名称片段与地区码均忽略大小写。地区码按库内原值精确匹配，未知时留空。保留默认 `target_category`，该参数仅用于判断项目归属。查到候选后可直接用 `inspect_provider(process_id)` 核对供方。

MCP 默认每页最多 6 条，允许请求 1 至 200 条。长结果按候选记录分页，描述超过 200 字符时标注 `description_truncated`。按实际返回的 `next_offset` 续页。指定地区时，`name_matches` 为名称匹配数，`total_matches` 为地区过滤后的匹配数。地区缺失的条目不属于任何指定地区。

1. 用 `health_check` 验证 IPC 响应。当前 IPC 客户端没有经核实的活动库标识，`database_identity.status` 返回 `unknown`。在 openLCA 中另行确认库名、版本和系统模型。不要把实体的 `library` 或 `version`、有效期和库版本混用。
2. 选定候选后用 `inspect_provider(process_id)` 核实。若已有流编号，可传 `flow_id` 交叉核对，编号不符时不会改用其他流。批量初筛可用 `validate_providers_batch`。仅当过程、流、唯一的定量参考交换、供应方向、正有限参考量和单位均可核实时，才可取得配对回执。产品按输出核对，废物处理按输入核对。取不到证据或配对失败时保留缺口。
3. 对照 `flow_description`、`reference_description`、`reference_amount` 和 `unit`，辨明现场数量与供应过程针对的量。单凭相同单位无法确认计量基准一致。查阅 `process_description`、`technology_description`、`period` 和 `location` 评估代表性。缺失说明会保留空值，长说明的截断由同名 `_truncated` 字段标记。
4. `transport_inputs` 扫描此过程直接输入中的质量×距离单位，`count` 记录检出数，`items` 最多提供 12 条，`truncated` 表示仅返回样本。`detected` 需核实哪些路线与独立配送相交。`none_detected` 仅表示没有发现上述单位，不能排除其他单位、上游过程或隐含配送。`unknown` 表示没有命中且存在单位不明的输入。配对回执不裁定边界或代理的适用性。

启用回执时由宿主预建并通过 `HARNESS_PROVIDER_DIR` 指定本轮专属目录。MCP 在该目录原子保存完整的 `<provider_receipt_id>.json`，包含来源描述和局部交换摘要，使用及分享时遵守数据库授权。角色不能传入存储路径。独立服务未配置目录时只读查询，不发放回执 ID。

只传过程编号并成功保存回执时，工具返回摘要。地区码取自同一过程的描述符，过程类别和标签按数据库原文展示，不推断市场角色。`basis_quotes` 和 `scope_quotes` 分别列出可用于计量和边界的完整字段引用，例如 `@flow_name`。引用前应根据原文确认适用性。`excerpts` 中的省略号表示仅展示开头，可用 `schema.read(provider_receipt_id=编号)` 查看回执。显式传入过程与流编号或未配置回执目录时仍返回完整记录。

## 产品系统和结果

优先复用已有产品系统。用 `query_descriptors` 找 `ProductSystem` 或 `ImpactMethod`，再按精确 UUID 调用 `inspect_system`。核对参考产品、功能单位及系统边界。图检查覆盖已记录的连接、参考过程可识别的技术流及各节点的可达性，仍需核实上游是否完整、供方是否适用。对缺连接的模型先查证，不按缺省供方补齐后声称已验证。

1. `solve_system(product_system_id, amount)` 的数量以该系统目标单位表示。保存完整环境流向量 `inventory`，包含方向、介质路径和地点。指定 `impact_method_id` 时另存 `impacts`。响应每表预览前三项，`counts` 列出完整行数。
2. `flow_ids` 和 `impact_ids` 每次合计可选 10 个分析目标。环境流 ID 若有重名方向或地点，传 `{"flow_id":"…","direction":"output","location_id":null}` 或填实际地点 ID。`contributions` 为各目标的过程直接贡献，技术流用供方 ID 加流 ID 区分，按绝对值排序并保留正负号。无损省略零项，在 `contribution_checks` 中保存数量与合计偏差。不能按过程累计含上游的总结果。
3. `inspect_system` 默认读取参考过程参数，可用 `context_id` 选系统中的另一个过程。查全局参数使用 `scope="global"`。核实参数已用于目标模型，再给 `solve_system` 增加一个 `parameter`，如 `{"name":"demand","context_id":"过程 UUID","baseline":2,"low":1.8,"high":2.2}`。仅全局参数省略 `context_id`。保留其他基线覆盖，分别重算选定目标，低值和高值均以相同参考需求求解。`scenarios` 是目标的输出量，不能直接当作百分比。没有观察到变化时须核对参数是否实际参与计算。
4. `read_system_result(system_receipt_id, section, offset=0, limit=20, search="")` 可读上述四张表。搜索按名称或 ID 过滤，使用 `next_offset` 续查，`indices` 保存过滤前的原行号，从零计。引用如 `system_…#/inventory/0`。宿主预建本轮 `HARNESS_SYSTEM_DIR`。完整回执包含模型与方法标识、各情景设置、结果、时间和释放状态。计算或释放失败时不签发成功回执。

### 新建系统的单独授权

只有已有参考过程可用但尚无适用产品系统时，才考虑 `create_system`。此操作会在当前数据库新建持久对象，默认节点未挂载。需由维护者在专用角色明确配置该操作，并由本机操作者限定 `HARNESS_CREATE_SYSTEM_PROCESS` 为唯一允许的参考过程 UUID。先在 openLCA 确认当前数据库和参考过程，建议使用工作副本。授权只应在指定任务期间启用。

该操作通过 openLCA 自动连接，优先采用默认供方和单元过程。它不会从映射稿自动创建前景过程，也不覆盖或删除对象。调用前登记本轮创建意图，同一运行中禁止重复创建。超时、回读或图检查失败时，数据库可能已经存在新对象。先在 openLCA 核对结果，不能通过重启运行盲目重试。

## 独立服务的其他能力

以下操作保留在独立服务中，当前 LCA 节点不能申请这些权限。

- `preflight_import_lci` 会读入 JSON-LD 实体并在 `operation_dir` 写入预检日志。
- `import_lci` 要求预检回执和稳定的请求 ID，导入前重新核对范围。
- `get_import_operation` 读取本地导入日志。IPC 超时后应先核对日志再决定是否恢复。
- `calculate_product_system` 执行影响评价并释放结果句柄。
- `cleanup_output` 预览清理范围。只有显式确认后才删除。

写入的项目分类由 `harness/tools/shared/control_openlca/category.py` 限定。
独立调用方应自行指定受控的 `lci_dir` 和 `operation_dir`。路径权限由
`path_scope.py` 读取调用进程提供的范围，未设置范围时不启用该项检查。

在仓库根目录运行 `uv run pytest src/tests/t_harness/tools/control_openlca src/tests/test_provider_evidence.py src/tests/test_provider_lookup.py src/tests/test_system_solver.py -q`
可执行离线回归测试，无需连接数据库。
