# Harness-driven LCA agents

多智能体在 harness 框架下进行合规化 LCA（Life Cycle Assessment，生命周期评价） 的项目。业务操作都在 Web 控制面板中完成。

![控制面板主页面：项目状态](docs/assets/images/readme/main_page.png)

## 从任务计划到报告

在控制面板的「任务计划」中填写研究设计，或上传自定义 Markdown。可选的[研究计划模板](harness/plan-templates/full-lifecycle.md)覆盖功能单位、参考流、系统边界、生产情景、分配与截断等要素。研究设计由用户在启动前提供。

[标准工作流](harness/workflows/README.md)依次执行 **前景清单 → 背景数据映射、模型构建与验证 → 计算、结果解释与质量评价 → 报告生成与交付**。最后一步只读已审核的计算与分析，交付 JSON 和 Markdown 报告。

## 前置要求

控制面板在 **Linux、macOS 和原生 Windows** 上运行。需要：

1. **[uv](https://docs.astral.sh/uv/getting-started/installation/)**：Python 包与项目管理。
2. **[Node.js 22+](https://nodejs.org/)**（自带 npm）。
3. **[openLCA](https://www.openlca.org/download/)** 桌面客户端。使用前打开目标数据库，并启用 IPC Server（默认 `127.0.0.1:8080`）。
4. ***Windows用户特别需求：** [Git for Windows](https://git-scm.com/download/win)。Pi Agent 的 bash 工具需要使用它自带的 `bash.exe`。


## 使用 Agent 运行本项目

用任意 AI agent（codex、claude、copilot、cursor 等）打开本仓库并新建对话，直接复制下面的提示词。

### 安装 / 打开 / 关闭 / 诊断

```text
请根据 .agents/skills/proj-ops 技能，为用户打开项目
```

关闭或重启：把「打开」改成对应口令即可。项目运行出问题时：

```text
请根据 .agents/skills/proj-ops 技能，诊断导致工作未正常结束的原因
```

### 新建或改工具包 / 工作流

```text
请根据 .agents/skills/harness-edit 技能，帮我新建（或修改）一个工具
```

可以通过合适的语言输入/参考文件上传，创建 agent 在 LCA 工作中所需要使用的技能/mcp （例如网络搜索、向量知识库读取）

```text
请根据 .agents/skills/harness-edit 技能，帮我新建（或修改）一个工作流
```

用于新建 agent 编排工作流，当你的 LCA 任务涉及到自定义的多 agent 协作时

更多 agent 能力与路由见 [AGENTS.md](AGENTS.md)；工具包 / 工作流目录约定见 [harness/tools/README.md](harness/tools/README.md)、[harness/workflows/README.md](harness/workflows/README.md)。


## 手动启停（备选）

与上面的 agent 项目操作等价。在仓库根目录执行：

```bash
npm start          # 等同 node src/scripts/start.mjs
npm run stop       # 停止后端、pi-runtime、前端，并清理本仓库残留的 MCP / 编排进程
npm run restart    # = stop + start，保证不会叠出第二个 pi-runtime
npm run status     # 只读：status=ready、partial 或 stopped，不启动也不停止
```

服务在后台常驻，关掉终端也不会停。请用 `npm run stop` 停止，不要靠 Ctrl-C 或直接关终端。只有用 `npm start -- --foreground` 前台运行时，Ctrl-C 才会做与 `npm run stop` 完全相同的清理。

## 开始 LCA 工作

浏览器打开终端打印的地址（默认 [http://127.0.0.1:3000](http://127.0.0.1:3000)）。设置、计划、执行与结果查看，请在应用内打开 **教程**。更多文档入口见 [docs/README.md](docs/README.md)。

> [!CAUTION]
> 当前项目处于开发阶段，部分功能不太稳定，使用agent操作openLCA数据库时，建议使用 `复制/备份` 后版本的数据库进行连接。
