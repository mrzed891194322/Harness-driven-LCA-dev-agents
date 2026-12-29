# control_openlca MCP

`main.py` 是连接 openLCA IPC 的 stdio 服务。在仓库根目录可用
`uv run python harness/tools/control_openlca/main.py` 启动。
`config.toml` 中 `[openlca]` 的 `ipc_host` 和 `ipc_port` 默认为
`127.0.0.1` 和 `8080`。环境变量 `OPENLCA_IPC_HOST` 与 `OPENLCA_IPC_PORT`
可覆盖设置。模型不能通过工具参数更改端点。

## 角色怎样使用查询

岗位在 `agents/<id>.yaml` 的 `tools` 下声明获准的操作，例如
`control_openlca: [health_check, query_descriptors]`。`harness.yaml` 的 `readonly_tools`
限定可选操作，Pi 只向角色开放已声明且获准的操作。查询角色没有本地导入目录或日志的读写权限。
映射节点默认给 `search` 分配下表前七项。

| 操作 | 用途 |
|---|---|
| `health_check` | 检查 IPC 响应，另核实活动库名称、版本和系统模型 |
| `query_descriptors` | 用名称片段检索实体 |
| `query_descriptors_batch` | 批量检索实体，最多 50 个关键词 |
| `get_process_details` | 查询过程的地域、定量参考和项目归属 |
| `get_flow_providers` | 按流查找供应过程，可按地域过滤 |
| `validate_providers_batch` | 核对最多 200 个过程与流的组合，返回提供方单位 |
| `inspect_provider` | 核对单组过程和流，获取参考量、定义、时期和直接运输输入线索，并在本轮保存回执 |
| `get_model_graph` | 查看产品系统的节点、边和断链 |

## 采用前如何核对

1. 用 `health_check` 验证 IPC 响应。当前 IPC 客户端没有经核实的活动库标识，`database_identity.status` 返回 `unknown`。在 openLCA 中另行确认库名、版本和系统模型。不要把实体的 `library` 或 `version`、有效期和库版本混用。
2. 按名称检索候选，用 `validate_providers_batch` 批量初筛。在准备采用某一组合时调用 `inspect_provider(process_id, flow_id)`。仅当过程、流、唯一的定量参考交换、供应方向、正有限参考量和单位均可核实时，才可取得配对回执。产品按输出核对，废物处理按输入核对。取不到证据或配对失败时保留缺口。
3. 对照 `flow_description`、`reference_description`、`reference_amount` 和 `unit`，辨明现场数量与供应过程针对的量。单凭相同单位无法确认计量基准一致。查阅 `process_description`、`technology_description`、`period` 和 `location` 评估代表性。缺失说明会保留空值，长说明的截断由同名 `_truncated` 字段标记。
4. `transport_inputs` 扫描此过程直接输入中的质量×距离单位，`count` 记录检出数，`items` 最多提供 12 条，`truncated` 表示仅返回样本。`detected` 需核实哪些路线与独立配送相交。`none_detected` 仅表示没有发现上述单位，不能排除其他单位、上游过程或隐含配送。`unknown` 表示没有命中且存在单位不明的输入。配对回执不裁定边界或代理的适用性。

启用回执时由宿主预建并通过 `HARNESS_PROVIDER_DIR` 指定本轮专属目录。MCP 在该目录原子保存与返回内容一致的 `<provider_receipt_id>.json`，包含来源描述和局部交换摘要，使用及分享时遵守数据库授权。角色不能传入存储路径。独立服务未配置目录时只读查询，不发放回执 ID。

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

在仓库根目录运行 `uv run pytest src/tests/t_harness/tools/control_openlca src/tests/test_provider_evidence.py -q`
可执行离线回归测试，无需连接数据库。
