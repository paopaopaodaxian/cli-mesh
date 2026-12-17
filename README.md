# CLI Mesh

**让 Codex 或 Antigravity 拆任务，让 Kimi 并行做，在本机看进度、查用量、审改动。**

给订单导出加一列，可能要同时改接口、表头和测试。三个任务分别跑在哪儿？谁还在等上游？测试通过后，哪些修改会写回项目？CLI Mesh 把同一段对话里的任务放在一张画布上，每条连线表示依赖，点开卡片就能查日志、产物和验收结果。

[运行演示](#先跑一次演示) · [接入主控](#接入-codex-或-antigravity) · [使用手册](docs/manual.md) · [Token 实测](docs/token-benchmark-0.5.md) · [MIT](LICENSE)

![Codex 分派接口、测试和界面三个并行任务，全部完成后由 Shell 运行回归测试](docs/images/canvas.png)

*CLI Mesh 0.5 实际界面。任务名称、对话和用量使用演示数据，审批截图来自下方可运行的示例。*

## 什么时候该换对话

会话顶部显示 Codex 或 AGY 最近的上下文估算和 Kimi 复用轮次。20 个节点可能大多是 Shell 检查，画布拥挤时可以分阶段开新画布。主控上下文快满时，点「生成交接摘要」，补充决定后复制给新对话。详见[上下文与交接](docs/manual.md#上下文与交接)。

## 先跑一次演示

在 macOS 上准备好 Python 3.11+、Git 和 `/bin/zsh`。项目只用 Python 标准库。这次演示只运行本地 Shell 命令，无需登录模型，也不消耗模型 Token。

```bash
git clone https://github.com/paopaopaodaxian/cli-mesh.git
cd cli-mesh
python3 examples/demo.py
```

打开终端打印的本机地址，选 **待确认 → 核对导出字段与中文表头 → 查看并确认**。两个任务分别在 Git 副本里加了 `status` 字段和「状态」表头，随后一起通过了检查。

- 点「批准并写回」，在另一个终端执行示例打印的 `git diff` 命令，就能看到两处改动。
- 也可以填写理由后驳回，临时源仓库会保持原样。

演示使用独立的临时目录和随机端口，不导入个人对话。按 Ctrl+C 退出并清理演示数据。

<img src="docs/images/approval.png" width="680" alt="审批窗口列出目标分支、验收命令，以及 export.py 和 labels.py 的变更">

## 三个可以照着用的场景

### 1. 多人分工式开发，最后一起跑测试

把下面这段交给已接入 CLI Mesh 的 Codex 或 Antigravity（AGY），按项目替换文件名和验收命令。

> 你负责确定订单导出的字段顺序和最终验收。用 CLI Mesh 建一张画布，把导出接口、导出按钮和测试分别交给 Kimi，并行执行，工作线分别叫 api、ui 和 tests。提前约定各自修改的文件，声明产物。三个任务都成功后，再由 Shell 运行回归测试。如果失败，告诉我哪个节点失败、哪些任务还没执行。

主控通过 `background=true` 派发任务，用 `parent_ids` 把三个任务设为回归测试的上游。某个任务失败时，下游会被阻断。修复后可单独重跑失败节点，再重跑被阻断的下游，历史日志仍能查看。

### 2. 连续评审需求，让 Kimi 记住上一轮的结论

> 用 CLI Mesh 让 Kimi 阅读退款规则，先整理申请条件。第二轮沿用 review 工作线，补充重复提交、超时重试和退款失败后的处理。把缺少业务依据的地方单列给我确认。

![AGY 主控下，第二个任务复用 review 会话，右侧展示本轮成果和用量](docs/images/reuse.png)

在同一主控对话、同一工作目录、同一标准 Kimi 适配器下，相关任务默认续接，换画布也能继续。每次派发仍有独立的节点和日志。并行工作可以分线，独立复核可用 `kimi_fresh=true`。默认达到 8 轮或最近上下文达到 48,000 Token 后，下次会携带近期交接摘要另开会话。[查看续接规则和参数](V0.5.md)

### 3. 让 AI 改代码，自己决定何时写回

> 在干净的 Git 仓库中，用两个 isolated 任务分别修改导出字段和表头。用 integration 合并两份改动并执行检查。停在待确认，让我看差异，不提交、不推送。

这就是开头演示的流程。适合改动需要复核的项目。**默认的 shared 模式会直接修改工作目录**，驳回不会撤销已发生的修改。需要先审后写，请用隔离副本和集中复验。[查看完整命令](V0.3.md)

## 复用会话能省多少 Token

我们用 24 次派发做了对照测试，四组任务合计从 351,842 降到 277,034 个 Kimi Token，减少 **21.26%**。在连续编写单测的那组，文件读取从 6 次降到 1 次。无需读取文件的短任务反而略有增加。

| 每组三轮 | 每次新开 | 复用会话 | 总量变化 |
| --- | ---: | ---: | ---: |
| Codex 接口核对同一文件 | 89,208 | 63,401 | −28.93% |
| AGY 接口核对同一文件 | 89,395 | 63,511 | −28.95% |
| 连续编写 Python 单测 | 133,363 | 109,770 | −17.69% |
| 独立短任务 | 39,876 | 40,352 | +1.19% |

每组只跑了一遍。数字包含缓存读取，仅统计对照任务的 Kimi 用量，不能直接换算成账单降幅。AGY 测试使用其 MCP 配置和独立测试对话，连接真实 Kimi 进程。[实验过程与复测方法](docs/token-benchmark-0.5.md)

<details>
<summary>查看用量面板，区分主控、派发任务、缓存读取和估算值</summary>

<img src="docs/images/usage.png" width="590" alt="示例用量按主控、模型和任务拆分，实报与估算分列">

</details>

## 接入 Codex 或 Antigravity

先安装并登录你要使用的命令行工具。主控任选其一。要复用 Kimi 会话，需安装支持 `--session` 的 Kimi CLI，项目实测版本为 2.10.0。

1. 在项目根目录运行 `python3 cli_mesh.py serve`，打开[本机观测台](http://127.0.0.1:3721)。macOS 也可使用仓库内的 `CLI Mesh.app`，请保留它与源码的相对位置。
2. 按[主控接入示例](docs/manual.md#mcp-server-接入)合并对应配置，替换为本机的绝对路径，重新连接 MCP 服务。浏览器用于观察任务，主控通过 MCP 工具派发。
3. 让主控使用当前对话 ID 创建画布，明确传入 `initiator=codex` 或 `initiator=agy`，后续使用返回的 `session_id`。这样同一对话下的多轮工作会归在一起。

| 主控要做的事 | MCP 工具 |
| --- | --- |
| 建立画布，记录主控任务 | `create_canvas` |
| 派发任务，约定文件、依赖和验收方式 | `dispatch_cli` |
| 等待结果，查看进度、交接摘要或 Token 用量 | `get_canvas_status` |
| 复查某次执行的日志 | `get_node_runs` |
| 查找同名文件，确认路径并关联后续复验 | `recheck_artifacts` |

例如任务声明交付 `report.html`，实际写入 `out/report.html`。观测台会提示候选路径。主控核实内容后可以[关联后续复验](docs/manual.md#产物路径复验)，不用再让 Kimi 执行一遍。

也可以[直接使用命令行](docs/manual.md#命令行示例)。[适配表](config/adapters.json)包含 Kimi、Codex、Claude Code、Qwen、Gemini 和 Shell。新增工具可参考[适配器示例](docs/manual.md#扩展多-cli-适配表)。

## 数据与权限

- 观测台默认在本机同步 Codex 和 AGY 的会话记录。若只想看手动派发的任务，用 `CLI_MESH_DISABLE_AGY_SYNC=1 python3 cli_mesh.py serve` 启动，这会关闭两端的自动同步。已有记录仍保留。
- 任务、提示词和日志默认保存在 `~/.cli-mesh`。只在可信设备上使用，勿向公网开放观测台。调用外部模型时，相关内容可能发送给对应服务商。
- Git 副本只隔离工作目录。命令仍以当前用户权限运行，部分适配器允许自动执行操作。使用前请检查配置，只运行可信任务。

## 开发与复用

```bash
CLI_MESH_DISABLE_AGY_SYNC=1 python3 -B -m unittest discover -s tests -v
```

[调度与接口契约](CONTRACT.md) · [交接与审批](V0.3.md) · [精简查询与用量统计](V0.4.md) · [会话复用](V0.5.md)

采用 [MIT 许可证](LICENSE)。欢迎复制、修改、分发和商用，请保留版权与许可声明。
