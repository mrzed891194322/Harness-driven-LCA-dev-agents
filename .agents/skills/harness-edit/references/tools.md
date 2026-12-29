# 注册只读 MCP

复制 [mass_units 示例](../templates/harness/tools/mass_units/) 到 `.local/harness/tools/`。包目录与 MCP 服务名一致。将 `mass_units.grams_to_kg` 放入需要换算的角色的 `tools` 列表，再运行配置检查。

- `.claude-plugin/plugin.json` 提供名称、版本与描述。
- `.mcp.json` 定义本地 stdio 服务器。`${CLAUDE_PLUGIN_ROOT}` 指向工具目录。入口路径应能在个人目录和共享目录使用。
- `harness.yaml` 在 `servers.<服务名>.readonly_tools` 中精确列出允许的操作。`write_tools` 和 `deny_tools` 不能赋给研究角色。工具名格式为 `服务名.操作名`，禁止通配符和系统保留服务 `harness_control`。
- 已有 CLI 可封装为参数受控的 MCP 操作，操作说明、单位及失败语义放进描述。不要暴露任意 Shell 或自由文件路径。只读标记是权限声明，仍需核查实现及其实际副作用。

调用参数和工具返回会用于运行排查。不要在工具描述、结果和诊断中回显凭据或放入无关原件。研究角色的读取授权由 Pi 执行，扩展服务本身应独立约束其文件与网络访问范围。

核实服务启动参数、必要的环境变量、返回结构、超时和样例。先检查装配，再在隔离环境验证已审核的本地服务。含真实凭据和商业数据库的测试单独记录。静态加载不能证明查询真的可用。

## 资料阅读

需要处理 PDF 的岗位显式加入 `tools: [file_reader.pdf_read, file_reader.pdf_search, file_reader.pdf_render]`，也可只选其中几项。没有原生路径读取权限。文字和办公文档沿用 `read(source=短编号)`。资料只选本轮项目，引用使用返回的完整 ID。按页读取与按偏移量续读的参数见[工具说明](../../../../harness/tools/file_reader/README.md)。

小字和易混的子图可调用 `pdf_render(source,page,region)`，保留 `region_ref`。纯文字模型无法核对图内读数时要记录缺口。

## 计算工具

按岗位分别授权 `calculation.evaluate` 和 `calculation.convert`。前者只要求 `expression`、`unit`，纯数字算式省去变量。具名公式可用 `values` 数值字典，需单位、出处、跨行引用或精确续算时用 `inputs`，两者互斥。后者只支持同量纲换算。

前景跨行在 `inputs` 中传 `name` 和 `item_id`，按行换算只传 `item_id` 和 `to_unit`。未入稿的中间结果可用 `calculation_id` 和 `to_unit` 直接换算，保留原计算依据。未入稿的中间步骤可按 `calculation_id` 续算。前景清单采用结果时记录最终回执，见[交付约定](schemas.md#前景清单)和[公式示例](../../../../harness/tools/calculation/README.md)。工具不会自动派工、改稿或审定数值。
