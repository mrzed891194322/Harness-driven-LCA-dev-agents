# control_openlca MCP

`main.py` 是连接 openLCA IPC 的 stdio 服务。在仓库根目录可用
`uv run python harness/tools/control_openlca/main.py` 启动。
`config.toml` 中 `[openlca]` 的 `ipc_host` 和 `ipc_port` 默认为
`127.0.0.1` 和 `8080`。环境变量 `OPENLCA_IPC_HOST` 与 `OPENLCA_IPC_PORT`
可覆盖设置。模型不能通过工具参数更改端点。

## 角色怎样使用查询

节点在 `agents.<角色>.tools` 中逐项声明 `control_openlca.<操作名>`，例如
`control_openlca.query_descriptors`。`harness.yaml` 的 `readonly_tools`
限定可选操作，Pi 只向角色开放已声明且获准的操作。查询角色没有本地导入目录或日志的读写权限。
映射节点默认给 `search` 分配下表前六项。

| 操作 | 用途 |
|---|---|
| `health_check` | 检查 IPC 响应，另核实活动库名称、版本和系统模型 |
| `query_descriptors` | 用名称片段检索实体 |
| `query_descriptors_batch` | 批量检索实体，最多 50 个关键词 |
| `get_process_details` | 查询过程的地域、定量参考和项目归属 |
| `get_flow_providers` | 按流查找供应过程，可按地域过滤 |
| `validate_providers_batch` | 核对最多 200 个过程与流的组合，返回提供方单位 |
| `get_model_graph` | 查看产品系统的节点、边和断链 |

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

在仓库根目录运行 `uv run pytest src/tests/t_harness/tools/control_openlca -q`
可执行离线回归测试，无需连接数据库。
