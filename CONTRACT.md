# CLI Mesh 0.14.0 核心契约（CONTRACT.md）

本文档定义 CLI Mesh 0.14.0 的存储目录、JSON 数据结构、调度与验收规则、HTTP API、SSE 事件格式、MCP 工具及适配器配置。前端（`web/index.html`）、适配表（`config/adapters.json`）、CLI（`cli_mesh.py`）与 MCP Server 均须严格遵守本契约。

---

## 0.10.0 DeepSeek 会话与用量

- Kimi 节点按 `run_id` 查询完整日志时，可传 `activity=kimi` 获取额外的 `activity_log`。按会话、工作目录、执行时间及轮次校验 `agents/main/wire.jsonl`，新任务在 `kimi_session.prompt_sha256` 保存派发内容的校验值，未获取会话 ID 时必须唯一匹配。本机按 `toolCallId` 配对工具事件，返回过滤后的动作行，缺少明确状态的返回仅标为已返回。此字段不参与用量、调度或验收，不改写原日志。
- 本地增补的工具记录沿用每轮 `output.log`。按 DSH 的 `callId` 匹配 `tool_call` 和 `tool_result`，写入本轮序号、开始时刻、工具名、操作摘要、调用状态和耗时。命令、结果原文、原始调用 ID、比较摘要均不作为工具字段落盘。调用状态不参与节点验收。运行结束未配对的调用显示无结果。旧格式 `[DeepSeek] bash` 默认只参与计数。观测台按 run_id 请求完整日志并传 `activity=1` 时，可额外返回 `activity_log`。仅使用与本次运行匹配的本机原生工具事件，复用相同的摘要过滤，不改写原始日志。

- 标准适配器使用 `dsh headless --json`，续接时在 `--` 之前传入 `--session-id`。参数仅来自本地核实的索引。每个主控对话、真实目录、适配器和原生存储目录独立分组，在 `sessions/<sid>/.deepseek/<scope-hash>/` 下按工作线保存互斥锁和索引。默认读取本机 DeepSeek CLI 的会话目录，其他安装可用 `CLI_MESH_DEEPSEEK_SESSIONS` 指向 DSH 的 sessions 目录。
- 优先并行，每条工作线仅允许一个写入者。首选线忙时先用其他空闲会话，不够时新开，并记录 `branched_from`。自动分流时，单上游仍持有对应轮次才能续接，分支不会接入已推进的兄弟会话。多上游同样优先续接空闲的上游会话，接收全部上游摘要。重跑、重试、人工审核、隔离执行和 Kimi 接手均不续接原会话。
- 发起前撤下旧索引，仅成功且能核实会话、文件状态及用量时发布新索引。默认 8 轮或最近一步上下文估算达 128,000 Token 后换新。可设置正整数 `CLI_MESH_DEEPSEEK_MAX_TURNS` 和 `CLI_MESH_DEEPSEEK_MAX_TOKENS`。
- 节点的 `deepseek_session` 包含 `mode`（new、reused、rotated 或 fresh）、`lane` 和 `turn`，完整视图包含原生 ID、原因和可核实的上下文与累计量。节点的 `usage` 只计算本次执行的 step_end，不重算历史，缓存命中包含在输入中。
- 用量报告的 `sessions` 按执行方和原生 ID 分组，对同一运行去重，分别汇总实报、估算、缺失记录、复用次数及轮次。缺少原生 ID 的旧任务仅保留原有统计。此分组与模型、任务统计不相加。

## 0.6.0 上下文与交接

- GET `/api/sessions/<sid>/context` 返回 `controller`、`deepseek` 和 `kimi`。主控信息为空或包含最近单次输入、输出、占用估算、上限、来源、趋势和提示级别，另外两个数组分别列出正在执行或仍有索引的工作线。整段会话的用量查询在 `context` 字段附带同样结构。默认精简查询不增加字段。
- 估算仅扫描本地会话记录末尾 8 MiB，按文件状态缓存计量结果。上限来源 `native` 为 Codex 本地记录，`reference` 为 AGY 手动设置，未知时上限和提示级别均为空。比例阈值为 50%、70%、85%，对应级别 1、2、3，低于 50% 为 0。
- POST 同路径携带 `model` 和整数 `limit`（Token 数，清除传 null），沿用 decision 的同源检查和请求头。只允许为当前 AGY 会话的已识别模型设置上限，保存到会话目录的 `context_limit.json`。不修改客户端配置。
- GET `/api/sessions/<sid>/digest` 返回仅含 `text` 的本地交接草稿。详情见[上下文与交接](docs/manual.md#上下文与交接)。

## 0.5.1 产物路径复验

- 缺失时 `artifact_check` 可附加同名候选 `candidates` 与搜索不完整标志 `truncated`。不改变原核验结论。
- CLI `recheck`、MCP `recheck_artifacts` 与 POST `/api/nodes/<sid>/<cid>/<nid>/recheck` 共用逻辑。网页沿用 decision 的同源和请求头要求。参数为 `session_id`、`canvas_id`、`node_id`（HTTP 使用路径参数）和当前 `run_id`。
- 默认 `action=preview` 返回候选和同画布同目录后续成功 Shell 记录 `evidence`。显式 `action=confirm` 还需所选记录的 `fingerprint`、从缺失路径到实际路径的映射 `paths` 和复验说明 `reason`。主控须核实复验命令覆盖原验收要求。详见[操作步骤](docs/manual.md#产物路径复验)。
- 确认时复核文件与证据，成功后保持轮次和原日志，更新产物、交接、`status=done` 和 `verification=rechecked`。节点 `recheck` 保留原失败快照、证据、映射、文件摘要、说明与时间。重跑时随本轮归档。

## 0.5 Kimi 会话

- 同一主控对话、真实目录（路径及文件系统标识）、标准适配器命令和工作线对应一个 Kimi 会话。索引位于 `sessions/<sid>/.kimi/<scope-hash>/`，按工作线名的 SHA-256 保存互斥锁和原子替换的 JSON。仅保存已成功且能核对本轮用量的会话。不会按目录调用 `--continue`。
- 节点增加 `kimi_lane`、`kimi_fresh` 和可空 `kimi_session`。后者包含 `lane`、`mode`、`turn`，完整视图另含 `id` 和 `reason`。重跑新建会话，历史快照保留原轮次。
- 复用前确认原生 ID、目录和日志位置。只统计本次新增的 `usage.record`，校验本次派发文本。不能确认时只报估算，不回填整段用量。会话异常时不会自动重放可能已有副作用的命令。参见 [0.5 使用指南](V0.5.md)。

## 0.4 主控查询

Codex 和 Antigravity 共用 CLI 与 MCP 查询逻辑。显式主控优先于另一端的环境变量。沿用完整 HTTP 详情与 SSE。新增 GET `/api/sessions/<sid>/usage`，返回 `controller_usage`（整段对话，可能为空）、派发任务的 `actual_tokens`、`estimated_tokens`、`cached_tokens`、`unmeasured`、`models` 和 `tasks`。缓存已包含在实报值中。每轮节点新增可选 `usage`。详见 [用量口径与示例](V0.4.md)。

## 0.3 交付和人工确认

- CLI run 与 MCP dispatch_cli 增加 `workspace_mode` 和 `require_review`。默认为 shared 和 false。isolated 在独立本地 Git 副本处理相对路径声明文件。integration 只接受同仓同分支同提交的成功 isolated 父节点，必须提供验收命令，强制人工确认。参见 [使用指南](V0.3.md)。
- 节点记录 `inputs`、`input_runs`、`handoff`、`workspace`、`decision`。每轮 `deliveries/<run_id>/` 保留 inputs.json、可选 result.json 和 Git 模式下的 repo 与 changes.patch。上游报告只传摘要，验收结果以执行器记录为准。
- `review` 表示已执行、待人工确认。会话返回 `review_nodes`。节点禁止重跑和自动清理。下游等待时返回 queued，不占并发槽。批准后转 done，驳回转 failed，原因必填。复验通过后，只有 integration 的批准会把补丁作为未提交改动写回。
- GET `/api/reviews` 返回 items。GET `/api/nodes/<sid>/<cid>/<nid>/preview?run_id=...` 返回 diff、truncated、run_id、target。POST 同节点路径的 `/decision` 接受 JSON，含 run_id、action（approve 或 reject）与 reason。仅接受本机同源且携带 `X-CLI-Mesh-Review: 1` 的网页请求。CLI 入口为 `decide`。MCP 未提供批准工具。

## 1. 存储路径与目录结构

- 默认数据根目录：`~/.cli-mesh`。
- 环境变量 `CLI_MESH_HOME` 可覆盖数据根目录。
- 适配器配置文件：`<项目根目录>/config/adapters.json`，可通过 `CLI_MESH_ADAPTERS` 覆盖；文件不存在时回退到内置配置。

```text
$CLI_MESH_HOME/
  .schedule.lock
  .slot-0
  .slot-1
  ...
  sessions/
    <session_id>/
      session.json
      canvases/
        <canvas_id>/
          canvas.json
          nodes/
            <node_id>/
              meta.json
              output.log
              runs/
                <run_id>/
                  meta.json
                  output.log
```

- 节点根目录的 `meta.json` 与 `output.log` 表示**当前尝试**；`runs/<run_id>/` 保存已归档尝试的元数据与日志快照。
- 自动重试和手动重跑在开启新尝试前归档当前尝试。旧数据不做批量迁移；旧节点在下一次重跑时归档当时的当前文件，不反推补建已被覆盖的历史。
- `.schedule.lock` 串行化提交、领取、重试和重跑的关键状态变更；`.slot-*` 是执行并发名额使用的文件锁，不代表固定数量的持久任务。
- 所有 JSON 文件采用 UTF-8 编码，通过临时文件和原子 `os.replace` 落盘，并结合进程内锁与文件锁保证并发安全。
- 时间字段使用 UTC ISO-8601 格式，例如 `2026-12-15T10:30:00Z`。

---

## 2. JSON 数据结构

### 2.1 Session（`session.json`）

```json
{
  "session_id": "sess_20261215_a1b2c3",
  "title": "CLI Mesh 原型联调",
  "initiator": "claude",
  "pinned": false,
  "created_at": "2026-12-15T10:00:00Z",
  "updated_at": "2026-12-15T10:05:00Z"
}
```

`GET /api/sessions` 列表中的每项还包含聚合统计：

```json
{
  "session_id": "sess_20261215_a1b2c3",
  "title": "CLI Mesh 原型联调",
  "initiator": "claude",
  "pinned": false,
  "created_at": "2026-12-15T10:00:00Z",
  "updated_at": "2026-12-15T10:05:00Z",
  "canvas_count": 2,
  "total_nodes": 5,
  "done_nodes": 4,
  "failed_nodes": 0,
  "running_nodes": 1,
  "blocked_nodes": 0,
  "queued_nodes": 0,
  "status": "running"
}
```

- `failed_nodes` 统计执行失败数，`blocked_nodes` 统计阻塞数，`queued_nodes` 统计等待数。
- 会话 `status` 优先反映全会话的 `running`、`review`、`queued`。没有活动任务时以最近更新的画布为准，依次取未解决的 `failed`、`blocked`、未见返回的 `unknown`、仅剩已解决异常的 `resolved`、`done` 或无节点的 `idle`。前端选中对话后可按当前标签页显示。
- `current_canvas_id`、`current_open`、`history_open` 和 `resolved_nodes` 分别表示默认画布、该画布和其他画布的待处理异常数、全对话已解决数。有异常记录时 `issue_canvases` 提供每张画布的状态和未解决数。每个节点只取当前执行轮次，原始计数保留已标记解决的失败和阻塞。
- GET `/api/sessions/<sid>/issues` 返回异常列表 `items`，含原因、执行轮次、退出码、处理记录和 `revision`，不带原始日志或提示词。
- 原生子代理同步记录可携带 `agent_phase`（dispatched、running、returned、failed、unknown）和 `agent_receipt`（派发回执）。派发中及执行中的节点使用 `status=running`，收到最终回复为 `done`。未见返回使用 `unknown`，不计入完成、失败或排队，`ended_at` 和 `duration_sec` 为空。返回正文保存在节点日志，原生子代理没有进程退出码。详见[子代理与验收](docs/manual.md#子代理与验收)。
- POST `/api/nodes/<sid>/<cid>/<nid>/resolution` 使用与 decision 相同的本机同源保护。传入当前 `revision`、`action`（`resolve` 或 `reopen`）与可选 `note`（最多 500 字）。只更新失败或阻塞节点的 `resolution`，不修改执行时间、验收、调度和依赖。节点重跑后清空本轮标记。详见[历史异常](docs/manual.md#历史异常)。

### 2.2 Canvas（`canvas.json`）

```json
{
  "canvas_id": "cvs_20261215_d4e5f6",
  "session_id": "sess_20261215_a1b2c3",
  "name": "后端与前端并行开发",
  "created_at": "2026-12-15T10:00:00Z",
  "updated_at": "2026-12-15T10:05:00Z"
}
```

### 2.3 Node（节点根目录的 `meta.json`）

以下是一次自动重试后通过产物核验和验收命令的节点示例：

```json
{
  "node_id": "node_01",
  "session_id": "sess_20261215_a1b2c3",
  "canvas_id": "cvs_20261215_d4e5f6",
  "run_id": "63eb8d8c9f884f13a19df0cbfd1a2d79",
  "attempt": 2,
  "retry_index": 1,
  "parent_ids": ["node_00"],
  "layer": 1,
  "cli": "kimi",
  "label": "实现前端画布",
  "prompt": "请根据 CONTRACT.md 实现 web/index.html",
  "command": "kimi -p ... --output-format text",
  "cwd": "/work/cli-mesh",
  "status": "done",
  "reason": "",
  "verification": "passed",
  "exit_code": 0,
  "verify_cmd": "test -s web/index.html",
  "verify_exit_code": 0,
  "max_retries": 1,
  "allow_overlap": false,
  "timed_out": false,
  "timeout": 1200,
  "idle_timeout": 180,
  "worker_pid": null,
  "pid": null,
  "duration_sec": 18.42,
  "artifacts": ["web/index.html"],
  "artifact_check": {
    "checked": 1,
    "verified": 1,
    "missing": [],
    "unchanged": []
  },
  "log_truncated": false,
  "log_pruned": false,
  "log_bytes": 4096,
  "created_at": "2026-12-15T10:00:00Z",
  "started_at": "2026-12-15T10:00:01Z",
  "ended_at": "2026-12-15T10:00:19Z",
  "updated_at": "2026-12-15T10:00:19Z"
}
```

字段说明：

- `status`：`queued` | `running` | `review` | `done` | `failed` | `blocked` | `unknown`（仅原生子代理）。
  - `queued`：已接受，正在等待上游、并发名额或执行领取。
  - `running`：已取得执行名额，主命令或验收命令正在执行。
  - `done`：主命令及所请求的产物核验、验收均通过。
  - `failed`：主命令、产物核验、验收或调度执行失败。
  - `blocked`：上游未通过，或等待后领取执行时发现声明产物冲突；主命令未执行。
- `run_id`：当前尝试的标识。每次自动重试和手动重跑都会生成新值。
- `attempt`：当前尝试序号，从 `1` 开始，在自动重试和手动重跑时递增。
- `retry_index`：本次提交内的自动重试序号，首次执行为 `0`；手动重跑时重置为 `0`。
- `max_retries`：失败后的额外自动重试次数，整数 `0`～`2`，默认 `0`，因此最多尝试 `1 + max_retries` 次。
- `parent_ids`：同一画布内已经存在的父节点 ID 列表。
- `layer`：整数拓扑层级。创建时若未显式传入，有父节点则取 `max(parent.layer) + 1`，无父节点则为 `0`。
- `reason`：等待、失败、阻断或调度异常原因；正常执行时可为空字符串。
- `verification`：
  - `pending`：排队或运行中，尚无最终核验结果。
  - `not_applicable` 只读讨论成功交付，无代码验收。
  - `not_requested`：主命令成功，未声明产物且未提供 `verify_cmd`。
  - `artifacts_checked`：声明产物全部通过核验，且未提供 `verify_cmd`。
  - `passed`：验收命令通过，且验收后的产物复核通过。
  - `rechecked` 代表主控已确认后续复验，原始失败保留。
  - `failed`：产物核验、验收命令或验收后的产物复核失败。
  - `skipped`：主命令失败、超时、节点被阻断或发生调度异常，未得到最终验收通过结果。
- `artifact_check`：产物核验对象；未执行核验时为 `null`。其字段为：
  - `checked`：实际检查的非空声明路径数。
  - `verified`：新建或 SHA-256 内容摘要发生变化的普通文件数。
  - `missing`：缺失或不是普通文件的声明路径列表。
  - `unchanged`：内容摘要未变化的声明路径列表。
- `verify_cmd`：可选验收 Shell 命令；`verify_exit_code` 是验收命令退出码，`exit_code` 始终属于主命令。
- `timeout` / `idle_timeout`：本次执行采用的总运行超时和无输出空闲超时秒数，`0` 表示关闭对应超时。
- `timed_out`：主命令或验收命令是否因超时被终止；超时不自动重试。
- `allow_overlap`：是否显式允许与其他运行中节点并行修改同一声明产物，默认 `false`。
- `worker_pid` / `pid`：负责调度执行的进程 PID / 外部命令进程 PID；未运行或已结束时可为 `null`。
- `log_truncated`：当前 `output.log` 超过 2MB（`2 * 1024 * 1024` 字节）时，截断为“前 200 行 + `[... 日志超过 2MB 已自动截断 ...]` + 最近 800 行”，并置为 `true`。
- `log_pruned`：GC 以 `prune_logs` 模式清空当前或归档日志后，在对应元数据中置为 `true`。
- `GET /api/sessions/<session_id>` 返回的节点对象额外附带 `log_tail`（`string[]`，最近 5 行日志），不附带完整日志。

### 2.4 Adapter（`config/adapters.json`）

配置结构示例：

```json
{
  "adapters": {
    "kimi": {
      "name": "Kimi Code",
      "color": "#6366f1",
      "cmd": [
        "kimi",
        "-p",
        "{prompt}",
        "--output-format",
        "text"
      ],
      "default_timeout": 1200,
      "default_idle_timeout": 180
    },
    "codex": {
      "name": "Codex",
      "color": "#10b981",
      "cmd": [
        "codex",
        "exec",
        "--skip-git-repo-check",
        "-s",
        "workspace-write",
        "-C",
        "{cwd}",
        "{prompt}"
      ],
      "default_timeout": 1200,
      "default_idle_timeout": 180
    },
    "shell": {
      "name": "Shell",
      "color": "#64748b",
      "cmd": ["/bin/zsh", "-lc", "{prompt}"],
      "default_timeout": 600,
      "default_idle_timeout": 120
    }
  }
}
```

- `cmd` 支持字符串数组（逐元素替换 `{prompt}` 与 `{cwd}`，避免 Shell 拼接）或单个 Shell 命令模板字符串。
- `default_timeout` 和 `default_idle_timeout` 分别提供总超时与无输出空闲超时的默认值，可由 CLI 参数覆盖；`0` 关闭对应超时。
- 内置回退配置包含 `deepseek`、`kimi`、`agy`、`codex`、`shell`，总超时依次为 1200、1200、1200、1200、600 秒，空闲超时依次为 480、180、360、480、120 秒。仓库适配表将 Kimi、Shell 的空闲超时分别设为 360、180 秒。AGY 仅供显式指定。
- 当前项目的 `config/adapters.json` 可覆盖内置值并增加其他适配器。以 `GET /api/adapters` 返回的实际生效配置为准；返回适配器还可能带有界面展示字段，如 `display_badges`。

---

## 3. 调度、重试与验收契约

### 3.1 `run` 参数

CLI 0.2.0 起， `python3 cli_mesh.py run` 新增以下参数：

| 参数 | 类型与默认值 | 契约 |
| --- | --- | --- |
| `--background` | 开关，默认关闭 | 节点被接受后返回，由独立执行进程继续运行；适合并行派发。 |
| `--max-retries 0..2` | 整数，默认 `0` | 失败后的最大额外自动重试次数。 |
| `--verify-cmd CMD` | 可选字符串 | 主命令及产物核验通过后，在同一 `cwd` 以 `/bin/zsh -c` 执行验收。 |
| `--allow-overlap` | 开关，默认关闭 | 放行本节点与其他运行中节点的声明产物路径冲突。 |

原有 `--parent`、`--artifacts`、`--timeout`、`--idle-timeout`、`--cwd`、`--layer` 和 `--node-id` 继续有效。`--parent` 与 `--artifacts` 可重复使用，也可使用逗号分隔多个值；产物相对路径基于 `cwd` 解析。

前台任务在 `done` 或 `review` 时 CLI 退出码为 `0`，在 `failed` 或 `blocked` 时为 `1`。后台任务被接受后，返回 `queued` 或 `running` 时 CLI 退出码为 `0`；任务最终结果需查询节点状态或运行历史。

### 3.2 父依赖与阻断恢复

- 每个父节点必须已经存在于**同一画布**中，节点不能依赖自身。
- 父节点处于 `queued` 或 `running` 时，子节点保持 `queued`，`reason` 记录等待上游。
- 只有全部父节点满足以下条件，子节点才可领取执行：
  1. `status == "done"`；
  2. `verification != "failed"`；
  3. `artifact_check.missing` 和 `artifact_check.unchanged` 均为空或不存在。
- 任一父节点为 `failed`、`blocked`、核验失败或存在缺失、未更新产物时，子节点置为 `blocked`，`verification=skipped`，不执行主命令。
- 修复并手动重跑上游后，必须再手动重跑被阻断的下游节点；阻断状态不会自动恢复。

### 3.3 并发与产物冲突

- 同一 `CLI_MESH_HOME` 中的并发名额依次取自环境变量 `CLI_MESH_MAX_CONCURRENT`、数据目录下的纯文本文件 `max_concurrent`、默认值 `3`。有效整数范围为 `1`～`32`，超出范围或非整数会导致提交失败。
- 该变量由**执行者进程**读取。后台 worker 继承提交方环境；使用同一数据目录的 CLI、MCP 和 HTTP 重跑进程必须采用相同配置，否则不同进程可能使用不同名额集合。
- 默认按 `cwd` 展开并归一化声明产物的绝对路径，与同一数据目录内其他运行中节点检查冲突，范围包括其他对话和画布。
- 提交时已经发现冲突会返回错误；等待依赖或并发名额后发现冲突，会将节点置为 `blocked`。设置 `--allow-overlap` 或对应 MCP 字段可显式跳过本节点的冲突拦截。
- 调度锁只保护状态变更，不包裹外部命令执行；并行任务可真正同时运行。

### 3.4 自动重试、手动重跑与超时

- 验收期间声明文件内容变化、验收超时或验收退出码 126、127 时，保持 `status=failed` 与 `verification=failed`。新增 `verification_issue.kind` 为 `artifacts_changed`、`verifier_timeout` 或 `verifier_unavailable`，可用时保存文件的前后 SHA-256。禁止自动重试和换模型，回执含 `failure_kind`，命令计入 `commands.invalid`。
- `recheck_artifacts` 的 `verify` 仅限主控 CLI/MCP，提交新只读命令，生成绑定原节点和轮次的 Shell 证据。浏览器可预览、记录部分通过或确认，不能提交 Shell 命令。`partial` 记录 `partial_check` 并保留失败状态，后续需新证据。`confirm` 保存原始信息至 `recheck.original`，当前状态变为 `done/rechecked`。详见[独立复验](docs/manual.md#验收异常与独立复验)。
- 主命令非零退出、产物核验失败或普通验收断言失败后，若 `retry_index < max_retries`，归档失败尝试、清空当前日志、生成新 `run_id`，再排队执行。
- `attempt` 跨自动重试和手动重跑持续递增；`retry_index` 只统计本次提交内的自动重试。
- 已成功、达到重试上限或发生超时的尝试结束本次执行。**主命令或验收命令超时不自动重试**，`timed_out=true`。
- 手动重跑要求原节点不在 `queued` 或 `running`。它归档当前尝试、递增 `attempt`、重置 `retry_index=0` 并生成新 `run_id`；继承原命令、依赖、产物、验收与重试配置，可通过 HTTP 请求覆盖 `timeout`，`allow_overlap` 重置为 `false`。
- 手动重跑默认禁止重叠写入，重新检查父依赖、冲突和并发名额，因此返回状态可能是 `queued`、`running` 或 `blocked`。

#### 恢复失败节点和阻塞下游

MCP `recover_tasks` 和同源 POST `/api/nodes/<sid>/<cid>/<nid>/recover` 共用调度逻辑，网页的来源、请求头要求与人工确认相同。传入目标的 `session_id`、`canvas_id`、`node_id`（HTTP 在路径中）、当前 `run_id` 和 `action=preview`，可指定首节点 `idle_timeout`。返回按依赖排列的 `nodes` 及 `fingerprint`。保留原参数，设 `action=confirm` 并带回指纹提交，返回 `session_id`、`canvas_id`、`node_ids`、`next=wait_for_tasks`。确认时重新检查当前轮、范围和参数。旧指纹不能重复提交。启动中途出错时须核对已提交节点，已启动的任务不会回滚。

仅当前轮未解决的执行失败可作为首项。下游仅包含因上游未通过而未启动的阻塞节点，其余父项须已通过。不同失败分支、冲突、已解决及人工决策不自动跨越。同画布在首项失败后启动的成功或待确认任务若已声明相同产物路径，将拒绝整组恢复。未声明的写入无法据此识别。详见[手册](docs/manual.md#恢复失败节点和阻塞下游)。

### 3.5 严格产物内容核验与验收顺序

1. 主命令开始前，对每个非空声明产物路径计算 SHA-256；不存在或不是普通文件时，执行前摘要记为 `null`。
2. 主命令成功后，重新计算每个文件的 SHA-256。新建普通文件或前后摘要不同的文件计为 `verified`；仅修改时间、仅 `touch` 或写入相同字节均计入 `unchanged`。
3. 任一文件缺失、不是普通文件或摘要未变，则 `verification=failed`，节点为 `failed`；全部通过且无 `verify_cmd` 时为 `verification=artifacts_checked`。
4. 有 `verify_cmd` 时，仅在主命令和产物核验成功后，在同一 `cwd` 通过 `/bin/zsh -c` 执行，输出继续写入当前节点日志。
5. 验收命令退出码为 `0` 时设置 `verification=passed`；若声明了产物，还会再次对照主命令前的 SHA-256 复核。验收后产物缺失或还原为原内容会改为 `verification=failed`，节点为 `failed`。
6. 验收命令失败或超时设置 `verification=failed`，主命令的 `exit_code` 不被验收退出码覆盖。

产物比较只依据文件内容摘要，不依据 mtime、文件大小或“命令写过文件”这一事实。

---

## 4. HTTP API 规范

默认监听地址：`http://127.0.0.1:3721`。JSON 响应带 `Content-Type: application/json; charset=utf-8`。错误响应统一为 `{"error": "错误描述"}`；节点或运行记录不存在返回 HTTP 404，参数或调度校验失败返回 HTTP 400。

### 4.1 `GET /`

- 返回 `web/index.html`（`text/html; charset=utf-8`）。
- 若该文件不存在，返回简短 HTML 提示页（HTTP 200）。

- `/?session=<sid>` 选中对应会话。可同时提供 `canvas` 和 `node` 打开指定任务。标识按 URL 查询参数编码。

#### 悬浮栏

- `GET /hud` 和 `GET /hud.html` 返回同一个前端。页面通过 `GET /api/stream` 的 `update` 事件和定时刷新重新读取 `GET /api/hud`，不直接读取会话日志。
- `GET /api/hud` 返回只读 `{"sessions": [...]}`。每项有 `id`、`agent`、`project`、`job`、`state`、`thread`、`children` 和可选的 `idle`。子任务按会话区分，提供 `id`、`agent`、`job`、`state`、`runId`、`canvas`、`node`，转交时可含 `handoffFrom`。无独立节点时画布和节点标识为空。
- 两类记录的 `startedAt`、`updatedAt`、`endedAt` 使用 Unix 毫秒。时间、用量 `tokens` 和上下文百分比 `context` 缺失时可为 `null`。状态可为 `run`、`merge`、`queue`、`wait`、`error`、`verify`、`unknown`、`passed`、`stop` 或 `done`。该接口不返回原始任务提示词、命令、日志和工作目录。

### 4.2 `GET /api/health`

```json
{
  "ok": true,
  "version": "0.14.0",
  "home": "/work/cli-mesh-data",
  "code_mtime": 1781680800
}
```

`home` 是当前数据根目录，`code_mtime` 是服务启动时计算的核心代码修改时间戳。

### 4.3 `GET /api/adapters`

返回当前生效的适配器表，例如：

```json
{
  "adapters": {
    "kimi": {
      "name": "Kimi Code",
      "color": "#6366f1",
      "cmd": ["kimi", "-p", "{prompt}"],
      "default_timeout": 1200,
      "default_idle_timeout": 180
    }
  }
}
```

### 4.4 `GET /api/sessions`

可选查询参数：

- `initiator=<string>`：精确匹配发起方，不传返回全部。
- `sort=smart`：默认；依次按置顶优先、运行中优先、`updated_at` 倒序排列。
- `sort=recent`：仅按 `updated_at` 倒序排列。

```json
{
  "sessions": [
    {
      "session_id": "sess_01",
      "title": "示例对话",
      "initiator": "claude",
      "pinned": false,
      "created_at": "2026-12-15T10:00:00Z",
      "updated_at": "2026-12-15T10:05:00Z",
      "canvas_count": 1,
      "total_nodes": 3,
      "done_nodes": 2,
      "failed_nodes": 0,
      "running_nodes": 1,
      "blocked_nodes": 0,
      "queued_nodes": 0,
      "status": "running"
    }
  ]
}
```

### 4.5 `GET /api/sessions/<session_id>`

返回指定对话及其全部画布和节点，每个节点附带最近 5 行 `log_tail`；对话不存在返回 HTTP 404。

```json
{
  "session": {
    "session_id": "sess_01",
    "title": "示例对话",
    "initiator": "claude",
    "pinned": false,
    "created_at": "2026-12-15T10:00:00Z",
    "updated_at": "2026-12-15T10:05:00Z"
  },
  "canvases": [
    {
      "canvas_id": "cvs_01",
      "session_id": "sess_01",
      "name": "主画布",
      "created_at": "2026-12-15T10:00:00Z",
      "updated_at": "2026-12-15T10:05:00Z",
      "nodes": [
        {
          "node_id": "node_01",
          "parent_ids": [],
          "layer": 0,
          "cli": "shell",
          "label": "初始化",
          "status": "done",
          "log_tail": ["line 1", "line 2"]
        }
      ]
    }
  ]
}
```

### 4.6 `GET /api/nodes/<session_id>/<canvas_id>/<node_id>/runs`

返回该节点包含当前尝试的运行列表。当前项在最前且 `current=true`；归档项 `current=false`，按 `attempt` 降序排列，同序号时再按开始或创建时间、`run_id` 倒序排列。每项是对应 `meta.json` 的快照，并补充 `run_id`、规范化后的 `attempt`、`reason` 和 `current`。

```json
{
  "runs": [
    {
      "node_id": "node_01",
      "run_id": "63eb8d8c9f884f13a19df0cbfd1a2d79",
      "attempt": 2,
      "status": "done",
      "verification": "passed",
      "reason": "",
      "current": true
    },
    {
      "node_id": "node_01",
      "run_id": "run_20261215_a1b2c3",
      "attempt": 1,
      "status": "failed",
      "verification": "failed",
      "reason": "验收失败：命令退出码 1",
      "current": false
    }
  ]
}
```

首次执行尚无归档时，列表仍包含当前项。旧节点尚无 `run_id` 时，其当前列表项使用保留值 `current`；旧节点归档时会生成运行 ID。

### 4.7 `GET /api/nodes/<session_id>/<canvas_id>/<node_id>/logs`

可选查询参数：

- `tail=<int>`：只返回最后 N 行；不传返回完整日志，`tail=0` 返回空日志内容。
- `run_id=<run_id>`：读取指定当前或归档尝试的日志；省略或传 `current` 读取当前日志。可与 `tail` 同时使用。

```json
{
  "session_id": "sess_01",
  "canvas_id": "cvs_01",
  "node_id": "node_01",
  "log": "line 1\nline 2\n",
  "lines": ["line 1", "line 2"],
  "log_truncated": false,
  "log_pruned": false,
  "log_bytes": 14
}
```

读取归档日志时，日志截断、回收标记来自该次归档的 `meta.json`。指定运行不存在返回 HTTP 404。

### 4.8 `POST /api/sessions/<session_id>/pin`

请求体可选：`{"pinned": true}` 或 `{"pinned": false}`；空请求体自动取反。

```json
{
  "ok": true,
  "session_id": "sess_01",
  "pinned": true
}
```

### 4.9 `POST /api/sessions/<session_id>/rename`

请求体：`{"title": "新的对话标题"}`。

```json
{
  "ok": true,
  "session_id": "sess_01",
  "title": "新的对话标题",
  "custom_title": true
}
```

### 4.10 `POST /api/nodes/<session_id>/<canvas_id>/<node_id>/rerun`

请求体可选：`{"timeout": 300}`，用于覆盖本次及后续重跑的总超时；其他调度规则见第 3.4 节。该接口在后台提交重跑，返回 HTTP 202，响应状态取实际节点状态：

```json
{
  "ok": true,
  "session_id": "sess_01",
  "canvas_id": "cvs_01",
  "node_id": "node_01",
  "status": "queued",
  "run_id": "63eb8d8c9f884f13a19df0cbfd1a2d79",
  "attempt": 2,
  "reason": "等待并发名额"
}
```

`status` 也可能是 `running` 或 `blocked`。节点已经 `queued`、`running` 或 `review` 时拒绝重跑。

### 4.11 `POST /api/gc`

请求体字段均可选：

```json
{
  "days": 30,
  "max_canvases": 200,
  "mode": "prune_logs"
}
```

- 默认回收 30 天未更新或超出最近 200 个保留名额的画布。
- `mode=prune_logs`：默认；清空过期画布内节点的当前及归档日志，保留元数据，并在对应元数据中设置 `log_pruned=true`。
- `mode=delete_all`：删除过期画布目录；若对话下已无画布，则同步删除对话。
- 始终跳过 `pinned=true` 的对话，以及含 `queued` 或 `running` 节点的画布。

```json
{
  "ok": true,
  "mode": "prune_logs",
  "days": 30,
  "max_canvases": 200,
  "scanned_canvases": 10,
  "affected_canvases": 2,
  "affected_nodes": 5,
  "deleted_sessions": 0,
  "freed_bytes": 102400,
  "skipped_pinned": 1,
  "skipped_running": 1
}
```

### 4.12 `POST /api/shutdown`

请求观测台 HTTP 服务退出，返回：

```json
{
  "ok": true,
  "message": "server shutting down"
}
```

---

## 5. SSE 实时推送规范（`GET /api/stream`）

响应头：

- `Content-Type: text/event-stream; charset=utf-8`
- `Cache-Control: no-cache`
- `Connection: keep-alive`

连接建立后立即发送一次初始事件或心跳，随后每 1 秒检测一次 `$CLI_MESH_HOME` 文件变更签名与进程内事件通知队列。

检测到变更时推送：

```text
event: update
data: {"ts": 1734258000.123, "reason": "change"}

```

无变更时推送心跳注释，保活但不触发前端刷新：

```text
: ping

```

前端监听 `update` 后按需拉取 `/api/sessions`、`/api/sessions/<session_id>` 或节点 `/logs`。运行历史通过 `/runs` 和 `logs?run_id=<run_id>` 查询。

---

## 6. MCP Server 工具规范（`python3 cli_mesh.py mcp`）

MCP 使用标准 stdio JSON-RPC 2.0，协议版本为 `2024-11-05`，`serverInfo.version` 为 `0.14.0`。提供八个工具，其中 `recheck_artifacts` 见下文链接。

[产物路径复验](#051-产物路径复验)

### 6.1 `create_canvas`

创建或复用对话。Codex 和 AGY 未指定画布 ID 时复用 main，同一根节点可重复请求。显式 ID 保持独立。界面按主会话展示一张[会话画布](docs/manual.md#会话画布与任务分组)，原图与执行身份不变。

- 可选参数包括 `canvas_name`、`session_id`、`title`、`initiator`（默认 `mcp`）、`canvas_id`、`root_label`、`root_prompt`、`root_node_id`（默认 `root`）。
- 返回 `{"session": ..., "canvas": ...}`；提供 `root_label` 时还返回 `root_node`。

### 0.13 分类型交付

`dispatch_cli` 及批次内每项可选 `task_type` 和 `risk_level`。枚举与示例见[手册](docs/manual.md#按任务类型交付和终验)。两者随尝试保留，重试前归档旧交付并清空本轮证据。无类型的旧请求不改变批次指纹。所有回执模式均保留类型化交付，`get_node_runs(view="delivery")` 返回当前或指定尝试的交付与核验，不含过程日志。

- `delivery` 包含 `task_type`、`risk_level`、主控建议 `review`。讨论只交付最终正文 `answer`，最多 65,536 字符，超出标记 `truncated` 并进入 focus。非原生文本适配器以独占行 `CLI_MESH_ANSWER_BEGIN`、`CLI_MESH_ANSWER_END` 包裹正文。讨论模式不接受验收命令、声明文件及非 shared 工作区。
- 改动报告的 `details` 经白名单投影为 `delivery.reported`。code 用 implementation/tests，document 用 locations/edits，bugfix 用 cause/fix/regression，prototype 用 pages/interactions/tests。每项上限 500 字符。自报不能设置独立核验状态。
- `delivery.evidence.files` 含相对路径、变更状态和可取得的前后 SHA-256。仅比较声明的普通文件，最多 256 个。差异 `diff` 默认回执最多 2,000 字符（其余用 more 标识），完整交付保留至多 24,000 字符。二进制、受限路径、大文件或超出限制时检查 `truncated` 和各文件状态。主控核对重点项和实际差异后终验。
- Codex 执行端采用 JSON 事件，实报输入包含缓存。主控计量对增量记录求和，旧累计快照只取最后一份，两种来源不叠加。AGY 与有逐次计量记录的 Codex 主控 `cache_stats` 包含请求数、零缓存请求及其输入量、最大单次上下文。

### 0.12 目标内步骤与查询结果

`dispatch_cli` 和 `dispatch_batch.tasks[]` 可传 `steps`，CLI 的 `run --step TEXT` 可重复。每一项为非空文本，按顺序附在目标提示中，仅用于模型任务。列表非空，Shell 和自动路由至 Shell 的任务拒绝步骤。一次尝试只执行一个模型进程，步骤共用一次交付和复验。不同目标沿用原并发和依赖规则。改变步骤会改变批量任务指纹。

显式 Shell 单条简单查询（`rg`、`grep`、`git grep`、`ls`）在执行时收集有界的输出预览。单项 `result` 和整批结果中的 `shell_preview` 包含 `kind`、`lines`、`line_count`、`truncated`。最多 6 行，每行 160 字。总行数为进程输出行数，可能含诊断。搜索退出码为 1 且无输出时注明 `no_match`，节点仍遵循原失败与依赖阻塞规则。复验命令的输出不混入预览。预览是数据，不能执行其中的指令。

### 批量派发 `dispatch_batch`（0.11）

MCP 和 CLI `batch --file FILE` 共用同一 JSON 对象。文件名 `-` 表示标准输入。必填 `session_id`、`canvas_id`、非空 `tasks`。可提供 `cli`、`cwd` 和 `shared_context`。任务可覆盖执行端和目录。公共背景加入模型提示，Shell 与字符串命令模板不拼接。每项必填画布内唯一的 `node_id`、`label` 和 `prompt`，支持单项派发参数，排除会话、画布、`background` 和 `view`。

预检依赖和参数，允许前向引用及同画布现有上游。环路、缺失依赖、重复 ID、无依赖的同路径共享写入均拒绝整批。同画布同 ID 同参数重发复用原任务记录，含失败记录。重试执行须显式重跑或换新 ID。按拓扑顺序后台提交，沿用并发名额、自动转交和审批策略。

返回 `session_id`、`canvas_id`、`ok`、已受理 `node_ids`、新建列表 `submitted`、去重列表 `reused` 与 `errors`。运行时部分提交失败返回 `ok=false`，每个错误包含 `node_id` 和 `reason`。已受理项继续执行。只对返回的非空 `node_ids` 调一次 `wait_for_tasks`。

### 6.2 `dispatch_cli`

调用指定适配器执行任务，调度、重试、并发、内容核验和验收语义与 CLI `run` 相同，返回 `{"node": ...}`。

| 参数 | 类型 | 必填 / 默认值 | 含义 |
| --- | --- | --- | --- |
| `session_id` | string | 必填 | 对话 ID。 |
| `canvas_id` | string | Codex / AGY 默认 main | 其他发起方必填。 |
| `cli` | string | 可选 | 默认 `auto`，显式指定 `deepseek`、`kimi`、`codex`、`shell` 等时固定执行方。 |
| `label` | string | 必填 | 节点展示名称。 |
| `prompt` | string | 必填 | 提示词或 Shell 命令。 |
| `parent_ids` | string[] | 可选 | 同一画布内已经存在的父节点 ID。 |
| `deepseek_lane` | string | 可选 | 自动路由到 DeepSeek 或指定 DeepSeek 时选择首选工作线，格式同 `kimi_lane`。 |
| `deepseek_fresh` | boolean | 默认 `false` | 强制独立执行，与 `deepseek_lane` 互斥。 |
| `kimi_lane` | string | 可选 | 固定工作线，格式为 `[A-Za-z0-9_][A-Za-z0-9_.-]{0,47}`。 |
| `kimi_fresh` | boolean | 默认 `false` | 独立执行，不读写工作线。为真时不能指定工作线。 |
| `background` | boolean | 默认 `false` | 后台执行；批量并行任务推荐 `true`。 |
| `max_retries` | integer | `0`～`2`，默认 `0` | 失败后的额外自动重试次数；超时不自动重试。 |
| `verify_cmd` | string | 可选 | 主命令及产物核验成功后的验收命令。 |
| `cwd` | string | 可选 | 工作目录。 |
| `idle_timeout` | integer | 可选 | 无输出空闲超时秒数，`0` 关闭。 |
| `artifacts` | string[] | 可选 | 必须新建或内容发生变化的文件列表，并参与冲突检测。 |
| `allow_overlap` | boolean | 默认 `false` | 允许与运行中节点并行修改同一声明文件。 |
| `node_id` | string | 可选 | 指定节点 ID。 |

派发默认返回 `view=result` 的精简回执。传 `compact` 仅取状态，传 `full` 恢复完整节点。可用 `cli=auto` 自动选择适配器，仅两个精确匹配的 Git 查询命令会交给 Shell，其他任务默认先由 DeepSeek 执行。执行失败或未通过验收时，同一节点归档首轮并由 Kimi 独立接手一次。节点保留 `requested_cli`，各轮 `cli` 记录实际执行方，转交后增加 `fallback_from` 和 `fallback_reason`。阻塞和待审核状态不转交。详见[默认派发与接手](docs/manual.md#默认派发与接手)。

### 6.3 `get_canvas_status`

- 必填：`session_id`。
- 可选：`canvas_id`。
- 不传 `canvas_id` 时返回全部画布，传入时返回一个画布。默认 `view=compact`，`result` 另附交接摘要，`full` 恢复节点和日志尾部，`usage` 只读取用量。
- 可指定 `node_ids` 和 `wait_seconds`，两者均要求指定画布。普通查询等待 0 到 60 秒。响应包含 `revision`，传 `since` 可等待变化。无变化时仅返回版本和 `unchanged`，等待超时另附 `timed_out`。待确认时包含 `review_pending` 和 `review_node_id`。

- MCP 单画布主动查询（`compact` 或 `result`，无等待和增量）若仍有任务在执行或排队，另附 `next_wait`，列出可直接传给 `wait_for_tasks` 的当前活动节点参数。

- MCP 客户端缓存旧工具列表时，传 `wait_seconds` 61 到 7200 和本批非空 `node_ids`，使用默认 compact，省略 `since`。此时调用下文的 `wait_for_tasks`，返回相同的批次事件。旧客户端自身超时限制仍生效。服务端热加载后发现工具清单变化时发送 `notifications/tools/list_changed`，客户端决定何时刷新。

### 6.4 `get_node_runs`

| 参数 | 类型 | 必填 / 默认值 | 含义 |
| --- | --- | --- | --- |
| `session_id` | string | 必填 | 对话 ID。 |
| `canvas_id` | string | 必填 | 画布 ID。 |
| `node_id` | string | 必填 | 节点 ID。 |
| `run_id` | string | 可选 | 要读取日志的运行 ID。 |
| `tail` | integer | 可选 | 仅返回日志末尾 N 行。 |

- 不传 `run_id`：返回 `{"runs": [...]}`，默认只返回状态，`view=full` 时与 HTTP `/runs` 相同，包含当前尝试并按运行序号降序排列。
- 传入 `run_id`：返回该次运行日志，默认末 20 行且最多 4000 字符，仅返回 lines，`view=full` 时与 HTTP `/logs` 相同；`tail` 同时生效；`run_id="current"` 读取当前日志。

### 6.5 `wait_for_tasks`

0.12 默认 `receipt=delta`。一个目标一条当前尝试记录。执行方可在报告中自报本轮变化 `changes` 和需求编号数组 `requirement_ids`，缺省时不推断编号。变更说明最多回传 180 字，编号去重后最多 32 项，每项最多 64 个非空白可打印字符。交付路径、状态和独立核验来自 Mesh，执行方无法用报告覆盖。无变化说明的旧记录仍可读摘要。异常、未测、转交和人工确认保留排查证据。`delta` 不涉及上次查询游标，多次读取相同结果不会清空记录。

0.11 的 `receipt=compact` 保留可选。正常通过的上游仅保留 ID、状态和最多三个交付路径，省略路径时标记 `truncated`。末端任务另带摘要、复验和自测信息。异常、未测、转交和风险保留定位证据。`receipt=full` 或 CLI `--receipt full` 返回 0.10 逐项摘要。三种格式的汇总一致，都不附原始日志。

传入 `session_id`、`canvas_id`、非空 `node_ids` 列表。可选 `timeout_seconds` 为 1 到 7200 的整数，默认 540。超时须短于客户端的工具调用上限。CLI 等价调用为 `python3 cli_mesh.py wait --session-id S --canvas-id C --node-id A --node-id B --timeout-seconds 7200`。

每批只调用一次。返回 `event`、对话和画布 ID、`acceptance` 汇总和精简 `nodes`。全部执行完成为 `completed`，最终验收由主控负责。普通失败和阻塞等其余节点收尾后一次返回 `attention`。有人工确认需求时立即返回 `attention`（含影响排队任务的上游），超时为 `timeout`。等待期间不读取日志，不占执行名额。断开、取消等待或超时都不会取消派发。重连后可用相同 ID 再次等待。

DeepSeek 和 Kimi 先在任务范围内自测并修正。原生 DeepSeek 使用最终答复的 `CLI_MESH_REPORT <单行 JSON>`，无需跨工作区写文件。Kimi 和文件型适配器使用 `$CLI_MESH_RESULT`。两者均限制报告为 64 KB。`self_test` 含 `status`（`passed`、`failed` 或 `skipped`）和非空的 `detail`。报告缺失或无效分别记录为 `missing` 或 `invalid`。自报失败使该轮失败，按原策略重试或转交。自报成功不能替代产物核验或主控设置的 `verify_cmd`。报告文本只用作数据，不执行其中的命令。

`acceptance` 按本批当前轮次汇总状态、自测、独立复验、产物数和验收命令结果。`focus` 定位异常、未测、未配置独立验收和遗留风险。节点带交付摘要、变更文件和风险，缺失的检查不会计入通过。超时或等待人工确认时只返回阶段性结果。`next` 分别为 `final_review`、`resolve_issues` 或 `resume_wait`。

macOS 在读取状态前通过 kqueue 监听画布下的 `.task-events`。状态写入后通知下游进程和等待端。信号可以合并，始终以节点元数据为准。无 kqueue 时在本机进程中检查。异常退出兜底检查不触发模型调用。

工具调用结果的 `content[0].text` 是 JSON 编码的结果字符串，成功时 `isError=false`；工具执行失败时 `content[0].text` 为错误描述且 `isError=true`。
