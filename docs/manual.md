# CLI Mesh 使用手册

[返回项目首页](../README.md) · [运行免模型示例](../examples/demo.py)

## 会话画布与任务分组

每个主会话默认打开一张会话画布，名称跟随对话。Codex 与 Antigravity 共用相同的本地规则，浏览、命名、分组、折叠和刷新都不调用模型。

- 默认展开运行中、排队中和待确认的组。没有活动任务时展开最近一组，其他组折叠。点组头单独切换，也可展开或折叠全部。手动选择保存在当前浏览器，活动状态改变时重新按默认规则显示。
- 原图之间分开归组。每张原图按创建时间排序，间隔达到 10 分钟或累计 8 项时另起一组。相邻派发间隔不足 1 分钟且上游相同的任务最多延至 12 项。同列节点之间没有直接依赖，实际执行时间以节点记录为准。
- 按开始时间为组编号。组头展示时间、参与方、进度和状态，悬停在编号上预览任务。分组只用于浏览，可能和实际业务阶段不同。组内和跨组依赖均用实线，折叠后连到组。点「原图」看完整关系，点「返回会话画布」回到分组。
- 拖动画布空白处平移，滚轮或加减按钮缩放。点击百分比恢复 100%，点「全览」查看全图，点「主控」回到派发起点。点或拖动右下角缩略图快速跳转。画布聚焦后可用方向键移动，按 0 全览。
- 「跟随执行」默认定位最新开始运行的任务。手动平移、缩放、展开折叠或查看节点会暂停跟随，再点「跟随执行」可恢复。点「定位异常」自动展开对应组并打开异常节点，关闭详情后再次点击可查看下一项。
- 主控进度只计执行任务，节点总数也包括原图中的真实主控。历史记录、日志、异常、审批、重跑和 Token 统计仍按原来的会话、画布和节点 ID 定位。手动创建的独立画布与原生子代理的同步记录均保留。

## 默认派发与接手

命令行省略 `--cli` 或 MCP 省略 `cli` 时使用 `auto`。普通任务先交给 DeepSeek。仅完整匹配 `git status --short` 或 `git diff --stat` 时直接调用 Shell。需要固定执行方时明确传 `deepseek`、`kimi` 或其他适配器名。Kimi 会话选项只用于明确指定 Kimi 的任务。

- DeepSeek 使用本机配置的 `dsh headless --json`。每次启动独立会话，模型、服务地址和凭据留在 DSH 配置里。支持逐步用量统计，未能核实完整用量时显示估算。运行时只记录工具名称和最终回答，不保存工具原始参数或思考事件。
- DeepSeek 执行报错、超时、没有有效最终结果、明确返回 `CLI_MESH_UNFINISHED` 前缀、声明的产物未通过检查或验收命令失败时，Kimi 在同一节点独立接手一次。默认不额外重试。显式设置的 `max_retries` 先用于 DeepSeek，超时直接转交。两次执行分别保留历史、日志和用量。手动重跑自动任务仍从 DeepSeek 开始。
- 共享目录会保留第一轮的改动，Kimi 可补齐剩余文件。隔离模式从原基线重新创建副本。等待审核、依赖阻塞、工作区准备失败不会触发换模型。Kimi 仍未通过时由主控处理。已发起外部操作的任务请固定执行方并由主控核对结果，避免重复执行。
- 声明 `artifacts` 和 `verify_cmd` 可让系统核实交付。模型回复成功但内容不符合业务要求时，主控仍需独立验收，必要时指定 `cli=kimi` 带上差异补做。

### 为什么 AGY 仍显示 Gemini，节点又显示 Kimi？

AGY 底部的模型负责当前对话。CLI Mesh 只选择派发任务的执行端。先检查这次 `dispatch_cli` 的参数，再看节点的运行历史。

| 看到的记录 | 含义 | 下一步 |
| --- | --- | --- |
| `requested_cli=kimi`，第一轮就是 Kimi | 主控指定了 Kimi | 想走自动路由，在原对话明确要求后续用 `cli=auto`，去掉 `kimi_lane` 和 `kimi_fresh` |
| `requested_cli=auto`，先 DeepSeek，后显示「Kimi 接手」 | 自动转交已发生 | 打开节点看转交原因和各轮日志，无需重复派发 |
| 已传 `auto`，新任务仍只有 Kimi，缺少上述路由信息 | 可能还在用旧版服务 | 核对 MCP 指向的项目路径。等运行中的任务结束后，重连 `cli-mesh` 并刷新工具列表 |

从 v0.8.0 原地升级时，已有 MCP 进程支持在后续工具调用时重载路由。若客户端缓存旧参数说明，先重连这一项 MCP 服务。刷新观测台只更新网页。已有任务不会中途换执行方。

### 只有一个执行端怎么办？

只装 Kimi 就固定 `cli=kimi`。使用 `auto` 仍会先尝试启动 `dsh`，找不到命令会留下退出码 127 的记录，再转给 Kimi。只装 DeepSeek 就固定 `cli=deepseek`，失败时交回主控处理。固定执行方也适用于限制数据流向的任务。自动转交会把原任务和失败原因交给 Kimi，可能产生第二次模型费用，不会继承 DeepSeek 的完整对话。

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

0.6 在会话顶部增加上下文估算。点开可看最近五次可用读数、剩余空间和各条 Kimi 工作线。「Token 用量」仍统计整段消耗。窗口占用、累计消耗和账户额度各自独立。

- **Codex** 从本地记录读取最近一次输入与输出，缓存已计入输入。上限采用同一记录里的 `model_context_window`。
- **AGY** 使用最近一次模型响应的普通输入、缓存读取和输出之和。点击「设置 AGY 上限」，按客户端 Context Window 分母填写 K 值，例如 512K 填 512。可修改或清除。只作用于本对话的对应模型，切换模型后不会套用。无需填写额度或登录信息。
- **估算方式** 按最近单次调用估算，压缩、工具调用和客户端计算口径会造成差异，以客户端为准。低于 50% 可继续，50% 起提醒留意，70% 起建议准备交接，85% 起建议完成阶段后换对话。缺少上限时不显示百分比。主控不会自动换对话。
- **Kimi** 显示可关联的复用工作线和当前轮次，达到轮次或上下文阈值时提示下次换新。默认阈值为 8 轮或 48,000 Token，独立任务和旧版缺失记录不参与估算。
- **画布** 按时间与任务数量自动分组。直接依赖可跨组，但须在同一原图。画布数量和节点数都不决定是否换主会话。

点「生成交接摘要」会在本机整理这条对话全部画布的任务记录。可以修改草稿、复制或下载 Markdown。关闭时放弃草稿修改。生成过程不调用模型，不读取主控聊天正文，不会自动发送。请补充没有记录在节点里的决定，核对任务名称、文件和风险后再分享。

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

## 对话名称

观测台按对话 ID 同步 Codex 侧栏名称。改名后，运行中的观测台会在下一轮同步时刷新，通常约 3 秒。若你在 CLI Mesh 里手动重命名，该名称只在本地生效，优先于 Codex 名称。画布名称仍用于区分同一对话下的不同任务。

## 从 0.2 升级

[0.3 使用指南与可运行示例](../V0.3.md) 介绍了成果交接、独立 Git 副本、集中复验和人工确认。默认沿用共享目录。需要控制代码写回时，请先派发 isolated 节点，再用 integration 节点复验，在观测台「待确认」查看差异。已连接的 MCP 客户端需重连一次才能发现新参数。

## 从 0.1 升级

原有对话和画布可直接打开。观测台刷新后，点开任务卡片可查看各轮日志。已建立的 MCP 连接需要重新连接才能发现新增参数和历史工具。旧版仍在运行的任务应先结束，再用新版接手。

同步调用仍为默认值。批量派发时设置 `background=true`，保存返回的 `node_id`，由 `get_canvas_status` 查询最终结果。只把本轮必须新建或改变内容的文件写入 `artifacts`。只读检查可以用 `verify_cmd` 指定验收条件。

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
| `--background` | 后台执行，节点被接受后即返回；批量并行任务推荐使用。 |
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
- `CLI_MESH_MAX_CONCURRENT` 控制同一数据目录内同时执行的任务数，默认 `3`，有效范围 `1`～`32`。等待依赖或并发名额的节点为 `queued`。
- 该环境变量由实际执行任务的进程读取，后台 worker 继承提交进程的环境。使用同一个 `CLI_MESH_HOME` 的 CLI、MCP 和 HTTP 重跑进程必须设置相同值。
- 默认按归一化后的产物绝对路径检查同一数据目录内的运行中节点，包括其他对话和画布。冲突会在提交时被拒绝，或在等待后的执行领取阶段将节点标记为 `blocked`；`--allow-overlap` 可显式放行。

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

每次执行尝试都有新的 `run_id`，`attempt` 从 1 开始递增，`retry_index` 记录本次提交内已重试的序号。进程非零退出、产物核验失败或验收命令失败都可按 `--max-retries` 自动重试；**超时不自动重试**，超时节点设置 `timed_out=true`。手动重跑仍可继续。

产物核验严格比较执行前后文件的 **SHA-256（sha256）内容摘要**，不以修改时间代替内容差异：

- 新文件或内容摘要变化的普通文件计为已更新；仅 `touch`、改写相同字节，仍为未更新。
- 任一声明产物缺失、不是普通文件或内容未变化，节点为 `failed`，`verification=failed`。
- 全部声明产物通过且没有 `verify_cmd` 时，`verification=artifacts_checked`。
- `verify_cmd` 只有在主命令成功且产物核验通过后才会执行；其退出码记录在 `verify_exit_code`，主命令退出码仍在 `exit_code`。验收通过为 `verification=passed`，失败为 `failed`，最终节点相应为 `done` 或 `failed`。验收后还会对照主命令前的摘要复核产物，产物缺失或还原为原内容也判为失败。

节点的 `status` 为 `queued`、`running`、`review`、`done`、`failed` 或 `blocked`；`reason` 记录等待、失败或阻断原因。`verification` 还可能是 `pending`（等待或运行中）、`not_requested`（未请求核验）或 `skipped`（主命令失败、超时、阻断或调度异常）。`artifact_check` 中的 `checked`、`verified`、`missing`、`unchanged` 给出产物核验明细。完整定义见 [CONTRACT.md](../CONTRACT.md)。

### 可复制的并行后验收示例

以下示例只使用 Shell，并把数据和工作文件放在两个新建的临时目录中。两个父任务互相等待对方的启动标记，以模拟并行；子任务等待两者完成后合并产物并执行验收：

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
  --prompt ': > a.started; for i in {1..100}; do [ -f b.started ] && break; sleep 0.05; done; [ -f b.started ] || exit 1; printf "alpha\n" > a.txt' \
  --artifacts a.txt --background --timeout 30

python3 cli_mesh.py run \
  --session-id demo_020 --canvas-id main --cli shell \
  --node-id parent_b --label "并行父任务 B" --cwd "$WORK_DIR" \
  --prompt ': > b.started; for i in {1..100}; do [ -f a.started ] && break; sleep 0.05; done; [ -f a.started ] || exit 1; printf "beta\n" > b.txt' \
  --artifacts b.txt --background --timeout 30

python3 cli_mesh.py run \
  --session-id demo_020 --canvas-id main --cli shell \
  --node-id accept --label "并行后验收" --cwd "$WORK_DIR" \
  --parent parent_a,parent_b \
  --prompt 'cat a.txt b.txt > result.txt' \
  --artifacts result.txt \
  --verify-cmd 'test "$(cat result.txt)" = "$(printf "alpha\nbeta")"'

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

## 扩展多 CLI 适配表

适配表位于 `config/adapters.json`。当前配置包含 `kimi`、`codex`、`claude`、`qwen`、`gemini` 和 `shell`；文件不存在时回退到内置的 `kimi`、`codex`、`shell`。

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

CLI Mesh 0.9.0 通过 stdio 提供 MCP Server，客户端会按需启动 `python3 cli_mesh.py mcp`，无需为 MCP 单独常驻进程。浏览器观测仍需运行 `python3 cli_mesh.py serve`。

只配置需要的客户端，合并到已有配置中，保留其他服务。先在项目根目录运行 `pwd` 和 `command -v python3`，将下面的脚本与 Python 路径替换为实际绝对路径。

### Codex

在 `~/.codex/config.toml` 中添加或更新这一节。

```toml
[mcp_servers.cli-mesh]
command = "python3"
args = ["/absolute/path/cli-mesh/cli_mesh.py", "mcp"]
```

### Antigravity 和其他 JSON 客户端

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

- **Antigravity**：在 MCP 设置中打开原始配置，将上述 `mcpServers` 项合并到 `~/.gemini/config/mcp_config.json`。
- **Cursor**：将上述配置写入全局 `~/.cursor/mcp.json`，或项目的 `.cursor/mcp.json`。
- **Claude Code**：可将同一配置写入项目 `.mcp.json`，也可直接执行：

  ```bash
  claude mcp add cli-mesh -- python3 /absolute/path/cli-mesh/cli_mesh.py mcp
  ```

如果客户端找不到 Python，将 `command` 改为 `python3` 的绝对路径。重载 MCP 配置后可使用五个工具。

1. `create_canvas`：建对话和画布，可选创建根节点。
2. `dispatch_cli`：派发任务。除原有参数外，支持 `background`（默认 `false`）、`max_retries`（整数 `0`～`2`，默认 `0`）、`verify_cmd`，以及 `allow_overlap`（默认 `false`）；并行派发推荐 `background=true`。
3. `get_canvas_status` 默认只返回精简状态。用 `wait_seconds` 等待，用 `view="result"` 取交接，用 `view="usage"` 查用量。
4. `get_node_runs`：查询运行历史；必填 `session_id`、`canvas_id`、`node_id`，不传 `run_id` 返回包含当前尝试的降序列表，传入 `run_id` 默认返回最后 20 行，可用 `tail` 限制末尾行数。
5. `recheck_artifacts` 用于[产物路径复验](#产物路径复验)。

`dispatch_cli` 的依赖、重试、并发、产物内容核验和验收规则与 CLI `run` 相同。

## 日志截断与回收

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
