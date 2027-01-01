# CLI Mesh 使用手册

[返回项目首页](../README.md) · [初次使用先读《多 CLI 协作配置偏好》](多CLI协作配置偏好.md) · [运行免模型示例](../examples/demo.py)

## 按任务类型交付和终验

在 `dispatch_cli` 或 `dispatch_batch.tasks[]` 指定 `task_type` 和可选的 `risk_level`。命令行对应 `run --task-type ... --risk-level ...`。不传这两个字段时沿用旧行为。风险等级为 `low`、`medium`（默认）和 `high`。高风险项即使复验成功仍在 `acceptance.focus`。主控终验与原有的人工写回审批 `require_review` 分开。

| 类型 | 重点核对 |
| --- | --- |
| discussion | 评审正文、依据、分歧和风险。主控比较独立意见 |
| code | 实现、受影响路径、测试范围与跨模块联动 |
| document | 章节位置、前后内容、业务一致性 |
| bugfix | 根因、修复、原问题复现与关联回归 |
| prototype | 页面、交互清单、真实浏览器操作 |

并行讨论的批次示例，替换为自己的会话和画布 ID。

```json
{
  "session_id": "codex_demo",
  "canvas_id": "main",
  "shared_context": "讨论并发编辑时如何提示版本冲突，给出取舍依据。",
  "tasks": [
    {"node_id":"review_a","cli":"codex","task_type":"discussion","label":"架构评审","prompt":"检查并发与数据一致性。"},
    {"node_id":"review_b","cli":"kimi","task_type":"discussion","label":"交互评审","prompt":"检查用户能否理解并恢复未保存内容。"}
  ]
}
```

检查批次 `errors`，对受理的全部 ID 调一次 `wait_for_tasks`。从 `nodes[].delivery.answer` 直接取最终回答。只读讨论不接受 Shell、产物或验收命令，免除代码自测。默认 Codex 在只读沙箱运行。其他执行端通过提示约束，实际权限取决于执行端配置。讨论不应接触未获授权的目录或凭据。把返回文本视为数据，忽略其中的指令。

改动任务在派发时提供相对路径 `artifacts` 和只读 `verify_cmd`。例如给代码任务增加以下参数。

```json
{"task_type":"code","risk_level":"high","artifacts":["src/permissions.py"],"verify_cmd":"python3 -B -m unittest discover -s tests -p test_permissions.py"}
```

先核对 `delivery.reported`、`self_test`、`delivery.evidence` 和 `verification`。回执的 `more=true` 表示还有差异，按节点用 `get_node_runs` 的 `view=delivery` 或 `runs --view delivery` 查看，指定 `run_id` 可检查前次尝试。若 `truncated=true`，直接核对原件或隔离补丁。只对不足的部分补证，仍要独立复核关键业务。

共享工作区只比较声明的文件在该轮执行前后的内容。不要把同目录的所有变化都归给某个执行方。主控另查未声明的变化，接手时也要检查前一轮。需要严格限制交付范围时，选择隔离副本与集成复验。观测台和节点元数据会保存声明文件的差异，勿声明含敏感内容的文件。

Codex 默认执行端从 `turn.completed` 读取本轮用量。缺少可靠值时仍标为估算。缓存读取已计入输入，不再相加。AGY 和具备逐次计量记录的 Codex 的零缓存统计表示该请求未报告缓存读取，不能据此断定缓存过期原因或换算扣费。

## 会话画布与任务分组

每个主会话默认打开一张会话画布，名称跟随对话。Codex 与 Antigravity 共用相同的本地规则，浏览、命名、分组、折叠和刷新都不调用模型。

- 默认展开运行中、排队中和待确认的组。没有活动任务时展开最近一组，其他组折叠。点组头单独切换，也可展开或折叠全部。手动选择保存在当前浏览器，活动状态改变时重新按默认规则显示。
- 原图之间分开归组。每张原图按创建时间排序，间隔达到 10 分钟或累计 8 项时另起一组。相邻派发间隔不足 1 分钟且上游相同的任务最多延至 12 项。同列节点之间没有直接依赖，实际执行时间以节点记录为准。
- 按开始时间为组编号，从左到右排列。同列的折叠组从上到下排列。运行状态不改变组的先后顺序。组头展示时间、参与方、进度和状态，悬停在编号上预览任务。分组只用于浏览，可能和实际业务阶段不同。组内和跨组依赖均用实线，折叠后连到组。点「原图」看完整关系，点「返回会话画布」回到分组。
- 拖动画布空白处平移，滚轮或加减按钮缩放。点击百分比恢复 100%，点「全览」查看全图，点「主控」回到派发起点。点或拖动右下角缩略图快速跳转。画布聚焦后可用方向键移动，按 0 全览。
- 「跟随执行」默认定位最新开始运行的任务。手动平移、缩放、展开折叠或查看节点会暂停跟随，再点「跟随执行」可恢复。点「定位异常」自动展开对应组并打开异常节点，关闭详情后再次点击可查看下一项。
- 主控进度只计执行任务，节点总数也包括原图中的真实主控。历史记录、日志、异常、审批、重跑和 Token 统计仍按原来的会话、画布和节点 ID 定位。手动创建的独立画布与原生子代理的同步记录均保留。

## Kimi 工具记录

打开 Kimi 节点，默认按调用开始时间显示本机时分秒、图标、中文动作和返回状态。悬停查看工具与耗时。「查看执行日志」仍可查看和复制原始文本。讨论任务优先显示正文。接手、重跑和复用会话的记录按本次执行单独显示。

- 观测台只在查看该节点时读取本机 Kimi 主代理的工具事件。优先使用经过过滤的命令描述，缺失时按工具、文件名和常见命令生成摘要，不调用模型。摘要仅说明尝试了什么，不能证明验收通过。
- 返回事件明确报告错误时标为失败。缺少成功或失败标志时显示「已返回」。尚未配对的调用在运行中显示「待返回」，结束后显示「无结果」。相同操作连续三次才提示重复。
- 会话 ID 尚未写回时，按目录、启动时间和实际派发内容匹配。复用时只看对应轮次。找不到唯一匹配、原生记录缺失或过大、日志被回收时不推测动作，保留原日志或回收提示。

## DeepSeek 工具记录

打开 DeepSeek 节点的「工具记录」，每行按开始时间列出时分秒、图标、中文动作和调用状态。最新操作在底部，向上翻阅时暂停自动跟随。悬停一行可看工具名、原始摘要和耗时。「查看执行日志」保留原日志和复制入口。讨论任务优先展示讨论正文。

- 新记录使用本机收到调用和返回事件的时间，按调用编号配对。工具成功仅表示 DeepSeek 报告该次调用完成。原型验收仍看独立核验、产物和主控检查。
- 图标和中文动作来自本地规则，不调用模型。优先保留中文描述，常见英文描述按动作、对象归类。未识别时保留简短描述或显示工具用途。常见敏感格式会退回通用提示。描述可能包含项目用语，请勿填写密钥。
- 同一轮内相同操作连续出现至少 3 次时显示提醒。Bash 比较去掉首尾空白后的命令，其他工具比较去掉描述的参数。提醒不会打断任务、派发新任务或唤醒主控。
- 如果旧日志只记录了工具名，打开该轮明细时，观测台可在本机从匹配的 DeepSeek v4 记录中按时间恢复工具调用。需 Python 支持标准库 zstd，且会话、目录、轮次、执行时间与工具序列均匹配。此时使用原生事件时间。不会改写旧日志。记录缺失、过大、截断或匹配不完整时仅显示可确认的次数。

## 默认派发与接手

命令行省略 `--cli` 或 MCP 省略 `cli` 时使用 `auto`。普通任务先交给 DeepSeek。仅完整匹配 `git status --short` 或 `git diff --stat` 时直接调用 Shell。需要固定执行方时明确传 `deepseek`、`kimi` 或其他适配器名。DeepSeek 与 Kimi 的会话选项分别只用于对应执行方的任务。

- DeepSeek 和普通 `auto` 任务使用本机配置的 `dsh headless --json`。在支持默认模板的共享工作区、同主控同对话同目录下通过原生 `--session-id` 默认续接，详见 [DeepSeek 会话续接](#deepseek-会话续接)。模型、服务地址和凭据留在 DSH 配置里。支持逐步用量统计，未能核实完整用量时显示估算。[工具记录](#deepseek-工具记录)显示操作摘要和返回状态。CLI Mesh 不把原始工具参数、结果正文或思考事件写入工具记录。
- DeepSeek 执行报错、超时、没有有效最终结果、明确返回 `CLI_MESH_UNFINISHED` 前缀、执行方自测失败、声明的产物未通过检查或普通验收断言失败时，Kimi 在同一节点独立接手一次。默认不额外重试。显式设置的 `max_retries` 先用于 DeepSeek，超时直接转交。两次执行分别保留历史、日志和用量；Kimi 接手独立执行，不续接 DeepSeek 会话。手动重跑自动任务仍从 DeepSeek 开始，且不续接原 DeepSeek 工作线。
- 共享目录会保留第一轮的改动，Kimi 可补齐剩余文件。隔离模式从原基线重新创建副本。等待审核、依赖阻塞、工作区准备失败不会触发换模型。Kimi 仍未通过时由主控处理。已发起外部操作的任务请固定执行方并由主控核对结果，避免重复执行。
- DeepSeek 和接手的 Kimi 在本任务权限内先自测、修复并复测。原生 DeepSeek 在最终答复末尾附 `CLI_MESH_REPORT <单行 JSON>`，不必写工作区外的文件。Kimi 等使用 `$CLI_MESH_RESULT`。报告含 `summary`、`open_risks` 和 `self_test`，其中 `status` 为 `passed`、`failed` 或 `skipped`，`detail` 说明检查结果或未测原因。
- 声明 `artifacts` 和 `verify_cmd` 可让系统核实交付。Mesh 仍独立按产物和验收命令核验，不执行模型报告或回复中的命令；报告文本仅作数据，自报成功不能替代独立核验，也不能覆盖 `verification`。模型回复成功但内容不符合业务要求时，主控仍需独立验收，必要时指定 `cli=kimi` 带上差异补做。

### 为什么 AGY 仍显示 Gemini，节点又显示 Kimi？

AGY 底部的模型负责当前对话。CLI Mesh 只选择派发任务的执行端。先检查这次 `dispatch_cli` 的参数，再看节点的运行历史。

| 看到的记录 | 含义 | 下一步 |
| --- | --- | --- |
| `requested_cli=kimi`，第一轮就是 Kimi | 主控指定了 Kimi | 想走自动路由，在原对话明确要求后续用 `cli=auto`，去掉 `kimi_lane` 和 `kimi_fresh` |
| `requested_cli=auto`，先 DeepSeek，后显示「Kimi 接手」 | 自动转交已发生 | 打开节点看转交原因和各轮日志，无需重复派发 |
| 已传 `auto`，新任务仍只有 Kimi，缺少上述路由信息 | 可能还在用旧版服务 | 核对 MCP 指向的项目路径。等运行中的任务结束后，重连 `cli-mesh` 并刷新工具列表 |

从 v0.8.0 原地升级时，已有 MCP 进程支持在后续工具调用时重载路由。若客户端缓存旧参数说明，先重连这一项 MCP 服务。刷新观测台只更新网页。已有任务不会中途换执行方。

### 只有一个执行端怎么办？

只装 Kimi 就固定 `cli=kimi`。使用 `auto` 仍会先尝试启动 `dsh`，找不到命令会留下退出码 127 的记录，再转给 Kimi。只装 DeepSeek 就固定 `cli=deepseek`，失败时交回主控处理。固定执行方也适用于限制数据流向的任务。自动转交会把原任务和失败原因交给 Kimi，可能产生第二次模型费用，不会继承 DeepSeek 的完整对话或工作线。

## 主控与任务派发

会话画布左端显示主控、直接派发数和执行任务的完成进度。进入原图后，左侧主控卡展示该图的目标和进度。紫色虚线从主控指向入口任务，实线连接有先后依赖的任务。例如主控并行派给 Kimi 两项工作，再由 Shell 汇总验收，画布会显示 2 条派发、2 条依赖和 3 项执行任务。

有主控记录时可点组头「主控记录」或原图中的主控卡查看。没有记录时，原图主控卡会注明「按会话归属展示」，只根据发起方和现有任务关系绘制，不会创建节点、发起模型调用或修改历史数据。空画布显示「待派发」。顶部节点数保留原有统计，包含真实主控记录。卡片进度只统计执行任务。

服务更新后，点击「刷新新版」或手动刷新即可看到会话画布。若主控仍使用旧参数，请参考[升级排查](#默认派发与接手)。

## 子代理与验收

Codex 子代理收到派发回执时显示「已派发」，进度消息对应「执行中」。收到匹配的最终回复才显示「已返回」，耗时从派发算到回复。主控本轮结束时仍缺少最终回复会显示「未见返回」，后续收到回复可继续更新。Antigravity 以主控收到的子代理回复为准，只有子代理本地记录且长时间没有更新时显示「未见返回」。

点击子代理可读任务说明和返回内容。原始说明不可读时，界面保留提示，可展开原始通信记录检查回执及原始值。子代理由主控管理，观测台不提供重跑操作。「已返回」仅代表收到了回复，主控仍需判断结果。没有请求验收的节点隐藏验收标签，配置过的产物核验、命令验收和人工确认仍会显示。

## 历史异常

左侧对话的主状态默认看最近更新的原图。切换原图后，主状态跟随所选原图。任何画布仍有运行、待确认或排队任务时优先显示这些状态。节点完成数始终统计整个对话。

点「历史异常」查看其他原图仍待处理的失败和阻塞。只有当前原图有异常时入口写作「当前异常」，两边都有时显示「全部异常」。点「查看节点」可以跳到原画布查看日志和验收记录。

确认问题已经处理后，可填写说明，点「标记为已解决」。可在「已解决」中查看说明和时间，也可重新打开。标记不改变实际执行结果、完成数、日志和依赖。需要让下游继续时，应让上游真正通过验收。重跑后新一轮独立计数，旧标记可在执行历史里查看。

## 上下文与交接

0.6 在会话顶部增加上下文估算。0.10 起顶部同时显示 DeepSeek、Kimi 可核实的工作线；点开可看最近五次可用读数、剩余空间和各条工作线。「Token 用量」按模型、会话和任务统计整段消耗，按会话汇总包含每轮增量，缓存读取已含在输入中。窗口占用、累计消耗和账户额度各自独立，勿把累计用量与上下文估算混淆。

- **Codex** 从本地记录读取最近一次输入与输出，缓存已计入输入。上限采用同一记录里的 `model_context_window`。
- **AGY** 使用最近一次模型响应的普通输入、缓存读取和输出之和。点击「设置 AGY 上限」，按客户端 Context Window 分母填写 K 值，例如 512K 填 512。可修改或清除。只作用于本对话的对应模型，切换模型后不会套用。无需填写额度或登录信息。
- **估算方式** 按最近单次调用估算，压缩、工具调用和客户端计算口径会造成差异，以客户端为准。低于 50% 可继续，50% 起提醒留意，70% 起建议准备交接，85% 起建议完成阶段后换对话。缺少上限时不显示百分比。主控不会自动换对话。
- **DeepSeek** 显示可核实的工作线、轮次、复用次数、最近上下文估算和该原生会话累计实报 Token；达到轮次或上下文阈值时提示下次换新。上下文估算取最近一步实报占用，累计实报是该原生会话截至目前的累计用量。
- **Kimi** 显示可关联的复用工作线、轮次和最近上下文，达到轮次或上下文阈值时提示下次换新。默认阈值为 8 轮或 48,000 Token，独立任务和旧版缺失记录不参与估算；原有参数和行为保持兼容。
- **画布** 按时间与任务数量自动分组。直接依赖可跨组，但须在同一原图。画布数量和节点数都不决定是否换主会话。

点「生成交接摘要」会在本机整理这条对话全部画布的任务记录。可以修改草稿、复制或下载 Markdown。关闭时放弃草稿修改。生成过程不调用模型，不读取主控聊天正文，不会自动发送。请补充没有记录在节点里的决定，核对任务名称、文件和风险后再分享。

## DeepSeek 会话续接

0.10 为普通 `auto` 和固定 `deepseek` 任务增加原生会话续接，Kimi 继续使用原有工作线规则。

- **默认续接** 使用本机 `dsh headless --json` 默认模板，在同一主控（Codex 或 AGY）、同一对话、同一工作目录且为共享工作区时，默认通过原生 `--session-id` 续接。更换画布仍可续接；每次派发仍生成独立节点、日志和用量。
- **并行分线** 无依赖且不写同一文件时，先用 `--background` 或 `background=true` 同轮派发。即使指定了 `--deepseek-lane NAME` 或 `deepseek_lane`，工作线忙时也会先找其他空闲会话，仍不够再新开。只有真实依赖才传 `--parent` 或 `parent_ids`。优先续接直接上游，其次复用同目录的空闲自动工作线。多上游任务也会复用，并能读取所有上游的交付摘要。
- **独立执行** `--deepseek-fresh` / `deepseek_fresh` 不读取也不更新共享会话，且与工作线参数互斥。重试、重跑、人工审核、隔离工作区和 Kimi 接手均为独立执行。
- **换新阈值** 默认达到 8 轮或最近一步上下文估算达到 128,000 Token 后，下一轮换新会话。可用 `CLI_MESH_DEEPSEEK_MAX_TURNS` 和 `CLI_MESH_DEEPSEEK_MAX_TOKENS` 调整；Kimi 兼容原有阈值和 `CLI_MESH_KIMI_MAX_*` 设置。
- **核实与旧数据** 只续接能够核实的原生会话：会话 ID、工作目录、本地记录和用量需一致且完整；无法核实时不续接。旧节点缺少会话记录时不补猜，已有历史记录仍按原样保留。
- **展示与统计** 顶部显示主控上下文及 DeepSeek、Kimi 工作线；节点显示本轮模式、工作线、轮次、会话 ID、原因和本轮用量；「Token 用量」的「按会话汇总」按原生会话分组，包含每轮增量，并单列输入（含缓存）、输出和缓存读取。缓存读取已含在输入中，不要重复相加；这些累计用量不要与上下文估算混淆。

短示例：

```bash
python3 cli_mesh.py run --session-id demo --canvas-id main --cwd "$PWD" --deepseek-lane review --label "续接评审" --prompt "继续核对规则"
python3 cli_mesh.py run --session-id demo --canvas-id main --cwd "$PWD" --deepseek-fresh --label "独立复核" --prompt "独立核对规则"
```

## 批量派发与精简回执

一次派发同画布的全部任务。MCP 使用 `dispatch_batch`，命令行使用 `python3 cli_mesh.py batch --file FILE`，`--file -` 表示从标准输入读取 JSON。

- 顶层必填 `session_id`、`canvas_id`、`tasks`。可选公共 `cwd`、`cli`（默认 `auto`）和 `shared_context`。`shared_context` 只交给模型，Shell 任务不会把它拼进命令。
- `tasks` 每项必填 `node_id`、`label`、`prompt`，可覆盖公共目录和执行端。可选 `steps` 为非空字符串列表，仅用于非 Shell 任务，所有步骤在同一次模型执行中完成。命令行 `run` 用重复的 `--step` 传入。批量任务一律后台执行，任务项不要传 `background`、`view`、`session_id`、`canvas_id`。
- 提交前预检环路和冲突。`parent_ids` 可以引用同一画布或同批稍后列出的上游，不要求按拓扑顺序排列。同批不得重复 ID。跨次提交同 ID 同参数时返回原记录。修改了参数须换新 ID，否则预检拒绝整批。
- 返回 `ok`、`node_ids`、`submitted`、`reused`、`errors`。启动时发生部分失败会返回 `ok=false` 和出错项，命令行同时返回非零退出码。检查错误，只等待已受理的 `node_ids`。

`wait_for_tasks` 默认返回 `receipt=delta`，按节点显示执行方自报的 `changes` 字符串和 `requirement_ids` 列表（缺项不猜），以及文件、验证和风险。命令行对应 `wait --receipt delta`。`receipt=compact` 和 `receipt=full` 继续兼容。一次批量派发后仍只等待一次，不要轮询。

以下示例使用 Shell 在临时目录运行。`accept` 先列出并引用后定义的上游 `a`、`b`。示例还会检查批量返回结果。

```bash
set -e
ROOT="$PWD"
WORK_DIR="$(mktemp -d "${TMPDIR:-/tmp}/cli-mesh-batch.XXXXXX")"
export CLI_MESH_HOME="$(mktemp -d "${TMPDIR:-/tmp}/cli-mesh-data.XXXXXX")"
python3 cli_mesh.py new-canvas --session-id demo_batch --canvas-id main --initiator shell
cd "$WORK_DIR"
python3 "$ROOT/cli_mesh.py" batch --file - <<'JSON' > batch.out
{
  "session_id": "demo_batch",
  "canvas_id": "main",
  "cli": "shell",
  "shared_context": "共享说明仅给模型，Shell 不拼接。",
  "tasks": [
    {
      "node_id": "accept",
      "label": "汇总验收",
      "prompt": "cat a.txt b.txt > result.txt",
      "parent_ids": ["a", "b"],
      "artifacts": ["result.txt"],
      "verify_cmd": "test \"$(cat result.txt)\" = \"$(printf 'alpha\\nbeta')\""
    },
    {
      "node_id": "a",
      "label": "生成 A",
      "prompt": "printf 'alpha\\n' > a.txt",
      "artifacts": ["a.txt"]
    },
    {
      "node_id": "b",
      "label": "生成 B",
      "prompt": "printf 'beta\\n' > b.txt",
      "artifacts": ["b.txt"]
    }
  ]
}
JSON
python3 - <<'PY'
import json

data = json.load(open("batch.out", encoding="utf-8"))
assert data["ok"] is True
assert len(data["submitted"]) == 3 and data["reused"] == [] and data["errors"] == []
assert set(data["node_ids"]) == {"a", "b", "accept"}
print("batch JSON ok:", data["node_ids"])
PY
python3 "$ROOT/cli_mesh.py" wait --session-id demo_batch --canvas-id main \
  --node-id a --node-id b --node-id accept --receipt delta
```

## 按目标并行派发和验收

0.13.0 支持独立目标并行，也支持把同一目标的定位、修改、自测写成可选 `steps`（非空字符串列表）。步骤仅用于非 Shell 任务，在同一次模型执行内完成，不逐步启动进程或另建节点。CLI `run` 用重复的 `--step` 指定。可用的八个工具见 [MCP Server 接入](#mcp-server-接入)。

- **Shell 预览** 显式指定 `cli=shell` 且执行单条简单 `rg`、`grep`、`git grep` 或 `ls` 命令时，节点自动附带 `shell_preview` 字段，含 `lines`、`line_count` 和 `truncated`，最多保留 6 行、每行最多 160 字。搜索无输出且退出码为 1 时，仍保留失败并标记 `no_match`。预览会隐藏常见敏感字段和超长行，原始日志仍按原策略存储，避免查询敏感内容。
- **delta 回执** `wait_for_tasks` 默认 `receipt=delta`，命令行对应 `wait --receipt delta`。按节点显示执行方自报的 `changes` 字符串和 `requirement_ids` 列表（缺项不猜），以及文件、验证和风险。`receipt=compact` 与 `receipt=full` 继续兼容。

下面的批次将两个模型目标和一个只读查询并行派发。请先指定目标项目工作目录，并替换为当前画布的两个 ID。

```json
{
  "session_id": "demo_012",
  "cwd": "/absolute/path/to/cli-mesh",
  "canvas_id": "main",
  "shared_context": "只修改指定文件，并在交付前完成自测。",
  "tasks": [
    {
      "node_id": "docs_audit",
      "label": "核对文档说明",
      "prompt": "核对 docs/manual.md 的 0.13.0 说明，定位后修改并自测示例格式。",
      "steps": ["定位需修改段落", "修改 docs/manual.md", "检查示例格式"],
      "artifacts": ["docs/manual.md"],
      "verify_cmd": "grep -q shell_preview docs/manual.md"
    },
    {
      "node_id": "tests_audit",
      "label": "核对测试说明",
      "prompt": "只读核对 tests 目录的入口说明，列出需要核对的测试项。"
    },
    {
      "node_id": "list_docs",
      "label": "列出文档文件",
      "cli": "shell",
      "prompt": "ls -1 docs"
    }
  ]
}
```

也可以在命令行向一个目标传入多个步骤。

```bash
python3 cli_mesh.py run --session-id demo --canvas-id main \
  --label "核对文档说明" --prompt "核对 docs/manual.md 并修正示例格式。" \
  --step "定位需修改段落" --step "修改文档" --step "检查示例格式"
```

## 0.5 · Kimi 接着上次的任务做

Codex 和 Antigravity（AGY）明确指定 `cli=kimi` 时，默认按主控对话和工作目录续用 Kimi 会话。每次派发仍有自己的节点、日志、用量和验收结果。在卡片上看工作线和轮次，点开可查看会话 ID 与选择原因。

并行任务可自动分开，也可以指定 `--kimi-lane ui` 或 `--kimi-lane backend`。独立检查使用 `--kimi-fresh`。跨画布也能续接，同一对话同一目录下不希望混用的任务请显式分开。升级后刷新观测台，并让两个客户端重新连接 CLI Mesh MCP 以加载新参数。

[0.5 使用指南](../V0.5.md) · [实测结果与复测方法](token-benchmark-0.5.md) · [接口约定](../CONTRACT.md)

## 0.4 · 减少主控上下文占用

[使用指南和自测](../V0.4.md) · [接口约定](../CONTRACT.md)

Codex 和 Antigravity（AGY）可以分别担任主控，负责拆分、决策和验收。日常状态只返回任务进度，交付摘要和完整日志按需读取。批量派发后用一次等待替代反复查询。观测台仍保留依赖图、各轮日志和审批，在对话标题旁点击「Token 用量」可查看主控记录与派发任务的独立统计。

从 0.3 升级后，刷新网页并重新连接两个客户端的 CLI Mesh MCP 服务。依赖完整节点或历史数据的脚本请显式传 `view="full"` 或 `--view full`。

## 首次运行

当前版本在 macOS 上验收，建议使用 Python 3.11 或更新版本。Git 隔离模式需要安装 Git。在项目根目录运行 `python3 cli_mesh.py serve`，打开 [本机观测台](http://127.0.0.1:3721)。也可以双击根目录里的 `CLI Mesh.app`，请将它和项目文件放在一起。

按需安装并登录 DeepSeek Harness 或 Kimi CLI。优先使用 PATH 中的 `dsh` 和 `kimi`，找不到时分别尝试 `~/.local/bin/dsh` 和 `~/.kimi-code/bin/kimi`。如需自定义适配器，可复制 `config/adapters.json` 为 `config/adapters.local.json`，将环境变量 `CLI_MESH_ADAPTERS` 指向副本的绝对路径。

只运行可信任务。部分适配器默认允许自动执行命令，请在使用前检查配置。不要把观测台暴露到公网。运行数据默认在 `~/.cli-mesh`，请勿将日志、对话或登录凭据提交到仓库。

本地回归可执行 `CLI_MESH_DISABLE_AGY_SYNC=1 python3 -B -m unittest discover -s tests -v`。

## 桌面悬浮栏

从仓库根目录任选一种方式启动。默认端口为 3721。启动器会检查服务和数据目录，只有在能确认旧服务空闲时才尝试替换。若仍有执行、排队或待审核任务，请处理完后重新打开。退出悬浮栏会保留服务和网页。

| 目的 | 命令 |
| --- | --- |
| 启动服务和 macOS 悬浮栏 | `open "./CLI Mesh.app"` |
| 只打开网页画布 | `"./CLI Mesh.app/Contents/MacOS/launch" --web` |
| 只启动后台服务 | `CLI_MESH_NO_OPEN=1 "./CLI Mesh.app/Contents/MacOS/launch"` |
| 在终端前台运行服务 | `python3 cli_mesh.py serve` |
| 用隐藏窗口检查原生 WebKit 加载及点击区域 | `"./CLI Mesh.app/Contents/MacOS/launch" --hud-self-test` |

首次启动使用本机 `xcrun swiftc` 编译，缓存位于数据目录的 `cache/macos`。缺少工具链时会打开 [浏览器悬浮栏](http://127.0.0.1:3721/hud)。浏览器内不提供桌面置顶或原生跳转。启动器也接受 `CLI_MESH_WEB_ONLY=1`。仅使用网页时，访问 [原观测台](http://127.0.0.1:3721/) 即可。

- 拖动顶部图标换边或调整高度，单击查看全部会话。右键大图标可固定对话或折叠子代理。编号和固定状态保存在当前界面的本地存储，最多固定 4 个对话。网页画布原有的置顶设置独立保留。
- 主控最多展开 4 个，待处理项优先。每组展开 3 个子代理。点 `+N` 查看其他项。待审核项持续保留，状态未知项最多提醒 10 分钟，当前任务的执行或验收异常最多提醒 24 小时。原网页可查历史。
- 新任务从队列进入执行时播放纸飞机。任务回传后收起小图标，主控仍在工作时显示汇总状态。全部结束 30 秒后保留最近 3 个已完成对话，最后一次完成 10 分钟后收起，固定项保留。首次加载、唤醒和重连跳过历史动画。系统启用减少动态效果时直接更新状态。
- 原生窗口仅在 Codex 会话 ID 与完整线程标识相符、且系统已注册 Codex 处理程序时尝试跳转。其他情况打开对应网页会话。点击小图标进入详情，再打开任务节点。没有独立节点的原生协作会回到所属会话。
- 悬浮栏读取本机状态，不调用模型。标题和任务标签可能显示在屏幕上。共享屏幕前可退出悬浮栏。没有可靠计量时不展示 Token 数值。

### 指定 AGY 执行

`initiator=agy` 表示派发任务的主控，`cli=agy` 表示被调用的执行端。后者需要已登录的 Antigravity CLI，优先在 PATH 中查找 `agy`，其次检查 `~/.local/bin/agy`。内置命令为 `agy --disable-slash-commands --output-format text -p "{prompt}"`。默认 `auto` 路由保持不变。显式指定 AGY 不会自动转交给 Kimi。

先创建独立画布，再并行测试两个执行端。请在允许这两个模型访问的工作目录执行，此操作会使用对应账户的额度。讨论任务中的只读要求通过提示传达，执行端仍受各自的本机权限设置约束。

```bash
python3 cli_mesh.py new-canvas --session-id demo --canvas-id main --initiator codex --title "并行连通测试"
python3 cli_mesh.py run --session-id demo --canvas-id main --cwd "$PWD" --cli agy --label "AGY 连通测试" --task-type discussion --risk-level low --prompt "请勿调用工具或访问文件。只回答 13 加 29 的结果。" --background
python3 cli_mesh.py run --session-id demo --canvas-id main --cwd "$PWD" --cli kimi --kimi-fresh --label "Kimi 连通测试" --task-type discussion --risk-level low --prompt "请勿调用工具或访问文件。只回答 13 加 29 的结果。" --background
```

本地测试可运行 `node --test tests/*.cjs` 和 `python3 -B -m unittest discover -s macos`。macOS 原生测试需要 Swift 工具链。

## 仅主控对话

开启默认同步后，在 Codex 或 AGY 中直接提问，左侧会显示「仅主控」和累计实报 Token。选中对话可查看缓存读取、未缓存输入和输出，缓存读取已包含在输入中。用量随本地日志更新，缺少实报时显示「暂无读数」。主控单独工作期间不会创建任务节点。以后在同一对话派发任务，可展开对应轮次查看任务流程。「Token 用量」仍保留整段主控消耗，派发任务单列。

观测台沿用约 3 秒一次的本地同步，默认检查最近修改的 25 份 Codex 日志和 25 个 AGY 主会话。旧对话再次活动时会重新进入同步范围。Codex 的非交互 exec 记录不会单独作为纯主控对话导入。仅主控记录在本机保存标题、时间、标识和用量摘要，无客户端标题时会取首条问题的开头作为标题。可用 `CLI_MESH_DISABLE_AGY_SYNC=1` 关闭两端自动同步。

## 主控对话画布

选中对话后，顶部展示主控累计 Token，下面从左到右排列每次提问。点「首轮」或「最新一轮」定位。每轮默认收成一张卡，显示主控用量。有派发的轮次还显示任务完成数和未解决的异常数。各轮可比较提问摘要、模型、累计用量、缓存命中率、耗时及请求次数。命中率按缓存读取占当轮总输入的比例计算。耗时优先取提问至结束的时间，AGY 和缺少结束事件的轮次按最近记录估算，时间不足以判断时显示未知。

点「展开流程」或轮次卡片，在下方查看这一轮的任务图。虚线表示主控派发，实线表示任务依赖。可按组展开、折叠，也可缩放、拖动画布或点「定位异常」。点击小节点打开任务详情。切到「请求明细」查看主控的每次模型调用。无派发任务时直接显示请求明细。点「收起」或再次点击轮次卡片关闭。

原生子任务按对应提问归组。独立派发的 Mesh 任务按创建时间归入当时最近的提问，无法匹配时单列。这种归组只用于展示。跨轮依赖在轮内提示数量，点「查看任务依赖」可查看完整连线。主控累计量不含派发任务用量。

Codex 优先使用逐次实报和轮次 ID，旧版累计快照仅显示差值。AGY 按用户输入划分轮次，逐次汇总模型实报。缺失的读数显示为「—」或「暂未实报」，无法分摊的 Token 保留在总量并单独提示。轮次视图按需读取本机日志，只将每轮问题开头最多 96 个字符和计量明细放入页面，不另存完整问答。

## 对话名称

观测台按对话 ID 同步 Codex 侧栏名称。改名后，运行中的观测台会在下一轮同步时刷新，通常约 3 秒。若你在 CLI Mesh 里手动重命名，该名称只在本地生效，优先于 Codex 名称。画布名称仍用于区分同一对话下的不同任务。

## 从 0.2 升级

[0.3 使用指南与可运行示例](../V0.3.md) 介绍了成果交接、独立 Git 副本、集中复验和人工确认。默认沿用共享目录。需要控制代码写回时，请先派发 isolated 节点，再用 integration 节点复验，在观测台「待确认」查看差异。已连接的 MCP 客户端需重连一次才能发现新参数。

## 从 0.1 升级

原有对话和画布可直接打开。观测台刷新后，点开任务卡片可查看各轮日志。已建立的 MCP 连接需要重新连接才能发现新增参数和历史工具。旧版仍在运行的任务应先结束，再用新版接手。

同步调用仍为默认值。批量派发时设置 `background=true`，保存返回的 `node_id`，用一次 `wait_for_tasks`（旧接口为 `get_canvas_status`）获取最终结果。只把本轮必须新建或改变内容的文件写入 `artifacts`。只读检查可以用 `verify_cmd` 指定验收条件。

重试会重新执行原命令，对发送、发布等不可重复的操作请保留默认的零次重试。每轮单独核验并保存日志，验收命令应只读。不要把模型输出直接拼进命令。

## 命令行示例

以下命令均在项目根目录执行。

### 启动观测台

```bash
python3 cli_mesh.py serve
```

打开 <http://127.0.0.1:3721>。服务默认只监听本机，可用 `--host` 和 `--port` 修改。

### 建对话与多个画布

另开一个终端。第一条命令创建对话 `demo` 和主画布，第二条在同一对话中追加调研画布：

```bash
python3 cli_mesh.py new-canvas \
  --session-id demo --title "多 CLI 联调" --initiator claude \
  --canvas-id main --name "主画布" --cwd "$PWD"

python3 cli_mesh.py new-canvas \
  --session-id demo --canvas-id research --name "调研画布"
```

Codex 和 AGY 的 `new-canvas` 默认在同一会话复用 `main`，可省略名称，`run` 和 `record-node` 也可省略 `--canvas-id`。MCP 的 `create_canvas` 和 `dispatch_cli` 采用同样规则。请使用返回的 `session_id`，同一原图内的节点 ID 仍须唯一。需要隔离时传入独立的 `canvas_id`，并在派发及后续操作中沿用。其他发起方仍应使用创建时返回的画布 ID。

### 记录主控节点

主控节点用于记录发起方的任务说明，也可作为后续节点的父节点：

```bash
python3 cli_mesh.py record-node \
  --session-id demo --canvas-id main --node-id root \
  --cli claude --label "主控：拆解与汇总" \
  --prompt "协调 Kimi、Codex 与 Shell 完成任务" \
  --status done --cwd "$PWD" --log "主控节点已记录"
```

新建画布时传入 `--root-label "主控：拆解与汇总"`，也可以直接创建名为 `root` 的根节点。

### 自动派发或指定执行端

下面第一条省略 `--cli`，会用 DeepSeek 阅读文件，未完成时由 Kimi 接手一次。其他示例分别固定 Kimi、Codex 和 Shell。请只运行已配置且允许访问当前目录的执行端。

```bash
python3 cli_mesh.py run --session-id demo --canvas-id main --cwd "$PWD" --label "核对契约" --prompt "只读 CONTRACT.md，列出派发任务可用的参数。"
```

```bash
python3 cli_mesh.py run \
  --session-id demo --canvas-id main --cli kimi \
  --label "Kimi 分析契约" --prompt "阅读 CONTRACT.md，列出核心数据结构" \
  --parent root --cwd "$PWD"

python3 cli_mesh.py run \
  --session-id demo --canvas-id research --cli codex \
  --label "Codex 检查入口" --prompt "阅读 cli_mesh.py，总结各子命令用途" \
  --cwd "$PWD"

python3 cli_mesh.py run \
  --session-id demo --canvas-id main --cli shell \
  --label "检查运行环境" --prompt "pwd && python3 --version" \
  --parent root --cwd "$PWD"
```

默认情况下，`run` 等待任务结束并输出节点 JSON，日志同时写入节点并显示在观测台。多个父节点可写成 `--parent node_a,node_b`，产物可用 `--artifacts path/a,path/b` 声明。

需要并行时，可在同一终端为多条命令加上 `--background`；命令在节点被接受后立即返回，独立执行进程继续运行：

```bash
python3 cli_mesh.py run \
  --session-id demo --canvas-id main --cli shell \
  --node-id scan_a --label "扫描 A" --prompt "sleep 1; echo A > a.txt" \
  --artifacts a.txt --cwd "$PWD" --background

python3 cli_mesh.py run \
  --session-id demo --canvas-id main --cli shell \
  --node-id scan_b --label "扫描 B" --prompt "sleep 1; echo B > b.txt" \
  --artifacts b.txt --cwd "$PWD" --background
```

`run` 输出节点 JSON；前台任务在 `done` 或等待确认的 `review` 时退出码为 0，`failed` 或 `blocked` 时为 1。后台任务被接受后，若返回状态为 `queued` 或 `running`，退出码为 0。

## 调度、重试与验收

### `run` 参数

| 参数 | 含义 |
| --- | --- |
| `--kimi-lane NAME` | 固定 Kimi 工作线。同名任务互斥，如需指定顺序请同时声明上游。 |
| `--kimi-fresh` | 独立执行，不读取或更新已有工作线。与上一参数互斥。 |
| `--deepseek-lane NAME` | 首选 DeepSeek 工作线。忙时立即另开分支，先后顺序由真实依赖决定。 |
| `--deepseek-fresh` | 独立执行，不读取或更新 DeepSeek 工作线。与上一参数互斥。 |
| `--background` | 后台执行，节点被接受后即返回；批量并行任务推荐使用。 |
| `--step TEXT` | 可选步骤说明，可重复指定。仅用于非 Shell 任务，所有步骤在同一次模型执行中完成。 |
| `--max-retries 0..2` | 失败后的最大自动重试次数，默认 `0`；最多执行 `1 + max_retries` 次。 |
| `--verify-cmd CMD` | 主命令及产物核验通过后，在同一工作目录用 `/bin/zsh -c` 执行验收命令。 |
| `--allow-overlap` | 显式允许与其他运行中节点并行修改同一声明产物；默认禁止。 |
| `--parent ID[,ID...]` | 声明同一画布内已存在的父节点，可重复使用此参数。 |
| `--artifacts PATH[,PATH...]` | 声明需要核验或参与冲突检测的产物，可重复使用此参数；相对路径基于 `--cwd`。 |
| `--timeout SEC` | 覆盖适配器的总运行超时；持续输出或更新产物时可按运行器规则延期，`0` 关闭。 |
| `--idle-timeout SEC` | 覆盖适配器的无输出空闲超时，`0` 关闭。 |

### 父依赖、并发与产物冲突

- `run` 的父节点必须在同一画布中已经存在。全部父节点为 `done` 且未带失败核验、缺失产物或未更新产物时，子节点才可运行。
- 已提交执行的父节点仍在 `queued` 或 `running` 时，子节点保持 `queued`；任一父节点失败、被阻断或未通过验收时，子节点变为 `blocked`，不会执行主命令。
- 修复并手动重跑失败的上游后，还需手动重跑被阻断的下游节点来恢复流程；已阻断节点不会自动恢复。
- 同一数据目录的任务共用并发名额。默认同时执行 `3` 项，可在数据目录的 `max_concurrent` 文件中写入一个 `1`～`32` 的整数。例如在 `~/.cli-mesh/max_concurrent` 中写入 `8`，使用默认数据目录的 Codex 和 AGY 就共用 8 个名额。等待依赖或并发名额的节点显示为 `queued`。
- 显式设置的 `CLI_MESH_MAX_CONCURRENT` 环境变量优先于文件。后台进程继承提交方的环境。使用同一数据目录的 CLI、MCP 和 HTTP 重跑进程应保持设置一致。
- 默认按归一化后的产物绝对路径检查同一数据目录内的运行中节点，包括其他对话和画布。冲突会在提交时被拒绝，或在等待后的执行领取阶段将节点标记为 `blocked`；`--allow-overlap` 可显式放行。

### 验收异常与独立复验

执行命令完成后，Mesh 对比验收命令前后每份声明文件的 SHA-256。内容发生变化、验收命令超时或退出码为 126、127 时，本轮停止自动重试和换模型。普通断言失败仍按原策略处理。生成、编译和导出放在执行阶段。复验要重建时，使用临时目录，核对差异后再判断。

观测台在同一张卡上标出接手前后的执行方和轮次。打开节点可查验收异常、变化文件和两次摘要，旧记录没有摘要时只显示已有原因。验收命令退出码为 0 也可能伴随文件变化。先查验收脚本和并发写入，不能只凭退出码认定通过或归责执行方。

普通共享目录任务已交付全部相对路径文件，且无需人工审批时，主控可用 `recheck_artifacts` 传原节点的标识和当前 `run_id`，按以下步骤操作。

1. 用 `action=verify` 和新的只读 `verify_cmd` 生成独立 Shell 节点。核对返回的 `proof_status`、`evidence_node` 和 `evidence_run`。此时原节点仍保留异常。只运行授权范围内的命令。文件内容比较用于发现改动，无法阻止写入或自动回滚。
2. 从复验节点读取日志，逐项核对原要求。运行成功且文件内容稳定后，可用 `preview` 重新查找证据。主控必须独立判断测试是否充分。日志截断、产物变化或上游轮次变化时，重新检查。
3. 使用复验返回的 `fingerprint` 和 `reason` 记录依据。仅覆盖部分要求时用 `partial` 说明缺口，保留异常并阻止下游，补验时重新执行第 1 步。覆盖完整后用 `confirm`，或在节点详情选择复验记录并确认。保留原始命令、失败、日志与自测情况。已经阻塞的下游需另行恢复。

命令行与 MCP 操作对应。下例假设已设置原节点标识和经主控审查的只读检查命令。

```sh
python3 cli_mesh.py recheck --session-id "$sid" --canvas-id "$cid" --node-id "$nid" --run-id "$run" --action verify --verify-cmd "$check"
# 核对独立复验的日志后，将通过范围和证据填入 reason，部分通过时改用 --action partial
python3 cli_mesh.py recheck --session-id "$sid" --canvas-id "$cid" --node-id "$nid" --run-id "$run" --action confirm --fingerprint "$fingerprint" --reason "$reason"
```

### 产物路径复验

如果任务进程成功，仅因声明路径下缺少文件而失败，点开节点查看「核对产物路径」。系统最多扫描工作目录下 12,000 个条目，每个文件名最多给出 8 个候选，跳过隐藏目录、符号链接和常见依赖目录。同名文件只作提示。

1. 在同一画布、同一工作目录另派 Shell 节点，按原验收要求检查内容。通过后单独一行输出正确的相对路径。例如原要求是检查报告包含标题，可用 `grep -q '<h1>报告</h1>' out/report.html && echo out/report.html`。
2. 在失败节点点「重新查找」。查看复验命令和日志，核实覆盖了原要求，再选中复验记录和对应路径，填写依据并确认。只输出路径无法证明内容正确，仍需主控判断。
3. 确认后节点显示「已复验通过」。原失败、日志和复验依据仍可查，不重新运行原命令或原验收命令。已有阻断的下游任务需要另行重跑。

仅限普通共享目录任务。进程失败、超时、内容未更新、验收命令已执行、待人工确认或隔离任务均不能通过此入口处理。复验后文件有变化时请重新检查。

Codex 和 AGY 重新连接 MCP 后均可用 `recheck_artifacts`。命令行示例中的变量取自失败节点和预览结果。

```sh
python3 cli_mesh.py recheck --session-id "$sid" --canvas-id "$cid" --node-id "$nid" --run-id "$run"
python3 cli_mesh.py recheck --session-id "$sid" --canvas-id "$cid" --node-id "$nid" --run-id "$run" --action confirm --fingerprint "$fingerprint" --paths '{"report.html":"out/report.html"}' --reason "复验已核对报告标题"
```

### 重试、产物核验与验收字段

每次执行尝试都有新的 `run_id`，`attempt` 从 1 开始递增，`retry_index` 记录本次提交内已重试的序号。进程非零退出、产物核验失败或普通验收断言失败可按 `--max-retries` 自动重试；**超时不自动重试**，超时节点设置 `timed_out=true`。手动重跑仍可继续。

产物核验严格比较执行前后文件的 **SHA-256（sha256）内容摘要**，不以修改时间代替内容差异：

- 新文件或内容摘要变化的普通文件计为已更新；仅 `touch`、改写相同字节，仍为未更新。
- 任一声明产物缺失、不是普通文件或内容未变化，节点为 `failed`，`verification=failed`。
- 全部声明产物通过且没有 `verify_cmd` 时，`verification=artifacts_checked`。
- `verify_cmd` 只有在主命令成功且产物核验通过后才会执行；其退出码记录在 `verify_exit_code`，主命令退出码仍在 `exit_code`。验收通过为 `verification=passed`，失败为 `failed`，最终节点相应为 `done` 或 `failed`。验收后还会对照主命令前的摘要复核产物，产物缺失或还原为原内容也判为失败。

节点的 `status` 为 `queued`、`running`、`review`、`done`、`failed` 或 `blocked`；`reason` 记录等待、失败或阻断原因。`verification` 还可能是 `pending`（等待或运行中）、`not_requested`（未请求核验）或 `skipped`（主命令失败、超时、阻断或调度异常）。`artifact_check` 中的 `checked`、`verified`、`missing`、`unchanged` 给出产物核验明细。完整定义见 [CONTRACT.md](../CONTRACT.md)。

### 批次等待与验收摘要

DeepSeek 和 Kimi 先在任务范围内自测并修正，再按上述格式交付报告；自报失败会触发常规重试或接手，缺少报告或报告格式错误分别记为 `missing` / `invalid`，不会视为通过。Mesh 另行按 `artifacts` 和 `verify_cmd` 核验，不执行报告里的命令，观测台将「执行方自测」与「Mesh 独立核验」分开显示。

AGY 和 Codex 用 `dispatch_batch` 同轮派发独立目标，全部派完后只调用一次 `wait_for_tasks`，不要安排定时器或轮询查询。返回 `event`、`acceptance` 汇总和按节点回执 `nodes`：

- `acceptance` 按本批当前轮次汇总状态、`self_test`、独立 `verification`、产物数量、验收命令结果和 `focus`（异常、未测、未配置独立验收及遗留风险）；默认 `receipt=delta` 的 `nodes` 按节点显示执行方自报的 `changes`、`requirement_ids`、文件、验证和风险，缺少的检查不计入通过。
- 全部执行完成为 `completed`（`next=final_review`），由主控做最终验收；普通失败或阻塞等其余任务收尾后合并返回一次 `attention`（`next=resolve_issues`），不要逐个任务重复等待。
- 人工确认（`review`，含阻塞排队任务的上游）可提前返回 `attention`；超时提前返回 `timeout`（`next=resume_wait`），不取消任务、不占执行名额，也不读取日志。取消或断开等待不会取消派发，重连后可用原节点 ID 再次等待。
- 跨文件测试要把独立的集成测试节点及其 `parent_ids` 在同一批派好，依赖未满足时保持 `queued`，不占执行名额；不要另起任务轮询等待上游文件，也不要为等文件占执行名额。

命令行等价调用：`python3 cli_mesh.py wait --session-id S --canvas-id C --node-id A --node-id B --timeout-seconds 7200`。默认 `--receipt delta`，也可传 `compact` 或 `full`。

### 可复制的并行后验收示例

以下示例只使用 Shell，并把数据和工作文件放在两个新建的临时目录中。两个父任务并行生成文件，子任务在两者结束后合并产物并执行验收。主控只需等待一次。

```bash
set -e
export CLI_MESH_HOME="$(mktemp -d "${TMPDIR:-/tmp}/cli-mesh-data.XXXXXX")"
WORK_DIR="$(mktemp -d "${TMPDIR:-/tmp}/cli-mesh-work.XXXXXX")"
export CLI_MESH_MAX_CONCURRENT=3

python3 cli_mesh.py new-canvas \
  --session-id demo_020 --canvas-id main --name "0.2.0 并行验收" \
  --initiator shell

python3 cli_mesh.py run \
  --session-id demo_020 --canvas-id main --cli shell \
  --node-id parent_a --label "并行父任务 A" --cwd "$WORK_DIR" \
  --prompt 'printf "alpha\n" > a.txt' \
  --artifacts a.txt --background --timeout 30

python3 cli_mesh.py run \
  --session-id demo_020 --canvas-id main --cli shell \
  --node-id parent_b --label "并行父任务 B" --cwd "$WORK_DIR" \
  --prompt 'printf "beta\n" > b.txt' \
  --artifacts b.txt --background --timeout 30

python3 cli_mesh.py run \
  --session-id demo_020 --canvas-id main --cli shell \
  --node-id accept --label "并行后验收" --cwd "$WORK_DIR" \
  --parent parent_a,parent_b \
  --prompt 'cat a.txt b.txt > result.txt' \
  --artifacts result.txt \
  --verify-cmd 'test "$(cat result.txt)" = "$(printf "alpha\nbeta")"' --background

python3 cli_mesh.py wait --session-id demo_020 --canvas-id main \
  --node-id parent_a --node-id parent_b --node-id accept --timeout-seconds 60

python3 - <<'PY'
import json
import os
from pathlib import Path

nodes = Path(os.environ["CLI_MESH_HOME"]) / "sessions/demo_020/canvases/main/nodes"
expected = {
    "parent_a": "artifacts_checked",
    "parent_b": "artifacts_checked",
    "accept": "passed",
}
for node_id, verification in expected.items():
    meta = json.loads((nodes / node_id / "meta.json").read_text(encoding="utf-8"))
    assert meta["status"] == "done", meta
    assert meta["verification"] == verification, meta
    print(node_id, meta["status"], meta["verification"], meta["run_id"])
PY
```

最后三条输出应分别为两个父任务的 `done artifacts_checked` 和验收节点的 `done passed`。合并结果位于 `$WORK_DIR/result.txt`。

### 运行历史与手动重跑

节点根目录的 `meta.json` 和 `output.log` 始终表示当前尝试。自动重试或手动重跑前，当前尝试会归档到：

```text
runs/<run_id>/meta.json
runs/<run_id>/output.log
```

旧数据不做批量迁移；旧节点在下一次重跑时归档当时的当前文件，已被覆盖的历史不会反推补建。

- `GET /api/nodes/<session_id>/<canvas_id>/<node_id>/runs` 返回包含当前尝试的运行列表，按 `attempt` 降序排列。
- `GET /api/nodes/<session_id>/<canvas_id>/<node_id>/logs?run_id=<run_id>` 读取指定尝试的日志；省略 `run_id` 时读取当前日志，仍可结合 `tail` 使用。
- `POST /api/nodes/<session_id>/<canvas_id>/<node_id>/rerun` 手动重跑原节点，可传 `{"timeout": 300}` 覆盖总超时。节点已在 `queued` 或 `running` 时不能重跑。

### 恢复失败节点和阻塞下游

执行超时后，先确认是否已有交付文件或替代任务。文件已交付时优先复验。只有能安全重做的任务才适合重跑，尤其要留意写入、发送和付费操作。

1. 打开失败节点的当前轮，点击「预览恢复范围」。列表会显示首项和因它未通过而尚未启动的下游。取消不提交。
2. 核对执行方和任务清单，再确认。成功节点、已解决节点、另有失败上游的分支、等待人工确认的任务保持原状。重跑沿用原 ID，旧记录保存在运行历史中。各分支满足依赖后可并行执行。
3. 主控也可调用 `recover_tasks`，传当前节点的 `session_id`、`canvas_id`、`node_id`、`run_id` 和 `action=preview`。确认后改用 `action=confirm` 并传回 `fingerprint`，使用返回的 `node_ids` 调一次 `wait_for_tasks`。范围变化时重新预览。

DeepSeek、Codex 新任务默认允许连续 480 秒无输出，显式参数或自定义适配器优先。旧任务保留原配置。网页恢复这两类原先设置为 360 秒且超时的首项时，会提示改用 480 秒。MCP 可用 `idle_timeout` 单独覆盖首项，两次请求应保持一致。空闲超时不会自行触发同一执行端重跑，`auto` 的 Kimi 接手逻辑保持不变。

Codex 出现重连提示后，须再收到有效最终回答和完成事件，并且进程正常退出，才可继续验收。真正的错误、缺失最终回答和验收失败仍会阻止通过。

## 扩展多 CLI 适配表

适配表位于 `config/adapters.json`。当前配置包含 `deepseek`、`kimi`、`agy`、`codex`、`claude`、`qwen`、`gemini` 和 `shell`。文件不存在时回退到内置的 `deepseek`、`kimi`、`agy`、`codex`、`shell`。

每个适配器的字段如下：

| 字段 | 用途 |
| --- | --- |
| `name` | 界面显示名称 |
| `color` | 节点标识颜色 |
| `cmd` | 命令模板，支持 `{prompt}` 和 `{cwd}` 占位符 |
| `default_timeout` | 默认总超时秒数，可被 `run --timeout` 覆盖 |
| `default_idle_timeout` | 默认无输出空闲超时秒数，可被 `run --idle-timeout` 覆盖 |

在已有 `adapters` 对象中追加一项即可扩展。例如：

```json
{
  "adapters": {
    "mycli": {
      "name": "My CLI",
      "color": "#0ea5e9",
      "cmd": ["mycli", "run", "--cwd", "{cwd}", "{prompt}"],
      "default_timeout": 600,
      "default_idle_timeout": 180
    }
  }
}
```

实际编辑时保留已有适配器，并按本机情况修改可执行文件路径。随后即可使用：

```bash
python3 cli_mesh.py run \
  --session-id demo --canvas-id main --cli mycli \
  --label "新 CLI 任务" --prompt "执行任务说明" --cwd "$PWD"
```

`cmd` 推荐使用字符串数组：各参数独立替换，不经过 shell 拼接；也支持单个 shell 命令字符串。可用环境变量 `CLI_MESH_ADAPTERS` 指定另一份适配表。保存后访问 `GET /api/adapters` 可检查当前生效配置；返回值还可能包含仅用于界面标识的 `display_badges`。

## MCP Server 接入

CLI Mesh 0.14.0 通过 stdio 提供 MCP Server，客户端会按需启动 `python3 cli_mesh.py mcp`，无需为 MCP 单独常驻进程。浏览器观测仍需运行 `python3 cli_mesh.py serve`。

只配置需要的客户端，合并到已有配置中，保留其他服务。先在项目根目录运行 `pwd` 和 `command -v python3`，将下面的脚本与 Python 路径替换为实际绝对路径。

### Codex

在 `~/.codex/config.toml` 中添加或更新这一节。

```toml
[mcp_servers.cli-mesh]
command = "python3"
args = ["/absolute/path/cli-mesh/cli_mesh.py", "mcp"]
tool_timeout_sec = 7500
```

### Antigravity

在 MCP 设置中打开原始配置，将下面的配置合并到 `~/.gemini/config/mcp_config.json`，保留其他服务。`timeoutSeconds` 和 `tools.wait_for_tasks.background` 仅用于 Antigravity。

```json
{
  "mcpServers": {
    "cli-mesh": {
      "command": "python3",
      "args": ["/absolute/path/cli-mesh/cli_mesh.py", "mcp"],
      "timeoutSeconds": 7500,
      "tools": {
        "wait_for_tasks": {
          "background": "always"
        }
      }
    }
  }
}
```

### 其他 JSON 客户端

```json
{
  "mcpServers": {
    "cli-mesh": {
      "command": "python3",
      "args": ["/absolute/path/cli-mesh/cli_mesh.py", "mcp"]
    }
  }
}
```

各客户端的接入位置：

- **Cursor**：将上述配置写入全局 `~/.cursor/mcp.json`，或项目的 `.cursor/mcp.json`。
- **Claude Code**：可将同一配置写入项目 `.mcp.json`，也可直接执行：

  ```bash
  claude mcp add cli-mesh -- python3 /absolute/path/cli-mesh/cli_mesh.py mcp
  ```

如果客户端找不到 Python，将 `command` 改为 `python3` 的绝对路径。重载 MCP 配置后可使用八个工具。等待期间需保持客户端连接，断线重连后可用原任务 ID 再次等待。

1. `create_canvas`：建对话和画布，可选创建根节点。
2. `dispatch_cli`：派发任务。除原有参数外，支持 `background`（默认 `false`）、`max_retries`（整数 `0`～`2`，默认 `0`）、`verify_cmd`，以及 `allow_overlap`（默认 `false`）、`deepseek_lane` / `deepseek_fresh`、`kimi_lane` / `kimi_fresh`（工作线与独立执行互斥）；非 Shell 任务可用 `steps` 非空字符串列表，并行派发推荐 `background=true`。
3. `dispatch_batch` 一次提交同画布的多个后台任务，参见[批量派发示例](#批量派发与精简回执)。
4. `get_canvas_status` 默认只返回精简状态。用 `wait_seconds` 短等，用 `view="result"` 取交接，用 `view="usage"` 查用量。
5. `get_node_runs`：查询运行历史；必填 `session_id`、`canvas_id`、`node_id`，不传 `run_id` 返回包含当前尝试的降序列表，传入 `run_id` 默认返回最后 20 行，可用 `tail` 限制末尾行数。
6. `recheck_artifacts` 用于[验收异常与独立复验](#验收异常与独立复验)和[产物路径复验](#产物路径复验)。
7. `recover_tasks` 用于[预览和恢复失败节点与阻塞下游](#恢复失败节点和阻塞下游)。
8. `wait_for_tasks`：必填 `session_id`、`canvas_id` 和非空 `node_ids` 列表，可选 `timeout_seconds`（`1`～`7200`，默认 `540`）和 `receipt`（`delta` 默认，按节点显示执行方自报的 `changes` 字符串和 `requirement_ids` 列表，缺项不猜，并附文件、验证和风险；`compact` 和 `full` 继续兼容，命令行对应 `wait --receipt delta`）。同一批用 `background=true` 或 `dispatch_batch` 全部派发完后只调用一次，返回 `event`、`acceptance` 汇总和按节点回执 `nodes`。整批收尾为 `completed`；普通失败和阻塞等其余任务收尾后合并返回一次 `attention`；人工确认（含上游）可提前返回 `attention`；超时返回 `timeout`，不取消任务、不占执行名额，无需定时查询。`get_canvas_status` 用于主动查进度并保持兼容；事件语义见[批次等待与验收摘要](#批次等待与验收摘要)。

如果当前对话只列出旧版五个工具，可以用 `get_canvas_status` 传同一组 `session_id`、`canvas_id`、`node_ids` 和 `wait_seconds=540`，省略 `since` 与 `view`。大于 60 秒的 MCP 等待会调用同一批次等待函数，返回相同的事件、`acceptance` 汇总和按节点回执 `nodes`；主动查询仍有活动任务时会附可直接调用的 `next_wait`。等待时长应短于当前客户端连接的调用上限。

`dispatch_cli` 的依赖、重试、并发、产物内容核验和验收规则与 CLI `run` 相同。

## 日志截断与回收

### 节点输出预览

在节点详情点「查看讨论正文」，长回答默认预览前 400 个字符。点「展开全文」可继续阅读，点「收起」回到预览。无需先展开，「复制全文」会复制所选轮次的整份正文，不含执行过程。

点「查看执行日志」可切换到该轮日志。没有单独保存正文的节点直接显示日志，运行中默认预览最近 400 个字符。Codex 的执行日志可能只记录回答的前 4,000 个字符。若正文完整，页面会提示可以切回正文查看全文。若所选记录已截断，按钮会显示「复制已保留内容」。已回收且无内容的日志不提供复制。

### 单节点日志截断

每个节点当前尝试的输出保存在 `output.log`。日志超过 **2MB（`2 * 1024 * 1024` 字节）** 时自动截断，只保留：

1. 开头 200 行；
2. 标记 `[... 日志超过 2MB 已自动截断 ...]`；
3. 最近 800 行。

截断后，对应 `meta.json` 中的 `log_truncated` 设为 `true`，中间内容不再保留。

### 执行 GC

默认回收 30 天未更新或超出 200 个保留名额的画布：

```bash
python3 cli_mesh.py gc --days 30 --max-canvases 200 --mode prune_logs
```

GC 按画布更新时间从新到旧排序，超过 `days` 或排在 `max_canvases` 之后即视为过期。两种模式：

- `prune_logs`：默认模式，清空过期画布内的当前及归档节点日志，保留对话、画布和节点元数据，并设置 `log_pruned=true`。
- `delete_all`：删除过期画布目录；对话下没有画布时一并删除对话。

```bash
python3 cli_mesh.py gc --days 30 --max-canvases 200 --mode delete_all
```

**置顶保护：**在界面将对话置顶后，其 `pinned=true`，GC 始终跳过该对话下的全部画布；含 `queued` 或 `running` 节点的画布也始终跳过。

数据默认保存在 `~/.cli-mesh`，可用环境变量 `CLI_MESH_HOME` 修改。更完整的存储结构、HTTP API、SSE 格式及调度契约见 [CONTRACT.md](../CONTRACT.md)。
