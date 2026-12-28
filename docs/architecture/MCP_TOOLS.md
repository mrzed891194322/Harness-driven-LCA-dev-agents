# 角色如何获得操作

## 控制服务

`src/backend/lca/control.py` 按角色生成 `harness_control` 的操作和参数约束。项目 ID、节点、身份、主文件和最近读取的修订由服务绑定。模型不能通过工具参数改写这些权限。

| 操作 | 用途 |
|---|---|
| `read()` | 读取主文件。用 `source` 读取本轮资料副本，用 `input` 读取已绑定的只读输入。 |
| `inspect_schema()`、`validate()` | 查看类型或主动预检。预检没有正式接收效力。 |
| `edit(changes)` | 授权写者执行 JSON Patch 的 add、replace、remove。空路径允许替换整份 JSON 对象。 |
| `send(to, message)` | 联系许可范围内的同事。成功后结束本回合。 |
| `pause(reason)` | 描述缺项并等待补料。再次启动时沿用已回存的稿件。 |
| `deliver()` | 仅本节点交卷人可以发起。拒收后当前角色可以自行修正、联系他人或请求补充。 |

## 业务服务

`pi.business_bindings` 只接入按名称获准的只读操作。内置映射的检索角色可以检查 openLCA 连接、查询候选及供应关系，前景清单默认不需要数据库。

工具包可用 MCP 封装已安装的 CLI 并提供方法说明。注册了服务并不代表每个角色都能使用它。准确配置 `server.operation` 并核查实际实现。见[个人 MCP 示例](../../.agents/skills/harness-edit/references/tools.md)。
