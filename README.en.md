# CLI Mesh

[简体中文](README.md) · **English**

**Coordinate coding agents from Codex or Antigravity. See who changed which files, what passed verification, and where a task got stuck.**

CLI Mesh runs on your machine. Your existing assistant plans the work and reviews the result. Mesh runs the command-line tools you choose, tracks dependencies, and shows every attempt on a local dashboard.

[Try the demo](#try-the-demo) · [Connect your assistant](#connect-your-assistant) · [Example prompts](#example-prompts) · [What's new in v1.0.0](#whats-new-in-v100) · [Token usage](#token-usage) · [MIT](LICENSE)

## What's new in v1.0.0

[CLI Mesh 1.0](https://github.com/paopaopaodaxian/cli-mesh/releases/tag/v1.0.0) is the first stable release. It keeps the CLI commands, eight MCP tools, HTTP endpoints, and on-disk data format from v0.14.0. No data migration is required. Let pending work finish, update the checkout, reopen the app, refresh the dashboard, and reconnect MCP.

## What's new in v0.14.0

On macOS, double-click **CLI Mesh.app** in the checkout or run `open "./CLI Mesh.app"` from the repository root. Drag the top icon to dock on either side. Click it to see every conversation or open the [original dashboard](http://127.0.0.1:3721/).

<p><img src="docs/images/hud-0.14.png" width="335" alt="Three Codex conversations and one AGY conversation, each with its own workers."> <img src="docs/images/hud-flight-0.14.webp" width="335" alt="Codex dispatches to AGY and Kimi. Paper planes show each dispatch and reply."></p>

*Browser captures with sample data. The desktop window has a transparent background.*

- Hover over a numbered controller to see its title. Workers appear below their own controller. Two DeepSeek tasks in the same conversation get separate A and B labels.
- The HUD shows up to four controllers and three workers per controller. Click `+N` for more. After 30 seconds of inactivity the last three completed conversations remain. After ten minutes only the launcher and pinned conversations remain.
- Right-click a controller to pin it or collapse its workers. Click a recognized Codex thread to reopen it. AGY and unidentified threads open on the dashboard. Worker details link to the task for approval, rechecks, or recovery.

The first native launch compiles a local helper with Xcode Command Line Tools. If compilation fails, the launcher opens the [browser HUD](http://127.0.0.1:3721/hud). Run `python3 cli_mesh.py serve` for web access only. The dashboard imports local Codex and AGY sessions by default. See [startup instructions](#start-the-dashboard) for the opt-out. When upgrading, let pending work finish, update the checkout, reopen the app, and reconnect MCP.

**AGY as a worker.** Sign in to both CLIs, then ask your controller to dispatch two independent read-only reviews with `dispatch_batch`, one with `cli=agy` and one with `cli=kimi`. Use `task_type=discussion` for each. Both workers use their own model accounts. Viewing the HUD makes no model requests. Automatic routing still starts ordinary work with DeepSeek and can hand it off to Kimi.

## Following a task on the dashboard

Imagine adding a status column to an order export. One task updates the API, another updates the column label, and a third checks that the two match. If the label is missing, open that task to see the diff and the failed check. You can fix just that part and resume the work that depended on it.

![Two tasks update the export and its labels in parallel. A shell check waits for both.](docs/images/mesh-0.8.png)

*The dashboard is in Chinese. This example uses v0.8 demo data and two Kimi sessions. The instructions below pair the Chinese controls with their English meanings.*

## Try the demo

On macOS, you need Python 3.11 or later, Git, and `/bin/zsh`. The demo uses only the Python standard library and local shell commands. It needs no model account, spends no model tokens, and leaves your conversations alone.

```bash
git clone https://github.com/paopaopaodaxian/cli-mesh.git
cd cli-mesh
python3 examples/demo.py
```

1. Open the local URL printed in the terminal. The demo creates a temporary Git repository and runs the two edits in separate copies.
2. Choose **待确认** (Pending review) → **核对导出字段与中文表头** (Check the export and column labels) → **查看并确认** (Review changes).
3. Look for `status` in `export.py` and `状态` in `labels.py`. The combined check has passed, but the original demo repository is still unchanged.
4. Choose **批准并写回** (Approve and apply). In another terminal, run the `git diff` command the demo printed to see both edits. Or choose **驳回** (Reject) and give a reason to leave the demo repository unchanged.

Press **Ctrl+C** in the first terminal to stop the server and remove the demo data.

<img src="docs/images/approval.png" width="680" alt="The review dialog shows the target branch, verification command, and changes to export.py and labels.py">

## Connect your assistant

Choose the tools you already use. You can also [run tasks from the terminal](docs/manual.md#命令行示例) without a controller app. The detailed manual and configuration guides are in Chinese.

| What you want to do | How to run it |
| --- | --- |
| Run a trusted local check | Choose `cli=shell`. No model CLI is required. |
| Use one provider for a task | Set `cli=deepseek` or `cli=kimi` to keep execution on that provider. |
| Let another agent take over unfinished work | Use `cli=auto` with DeepSeek Harness and Kimi CLI. Ordinary tasks start with DeepSeek. Kimi can make one independent attempt if needed. |

Install and sign in to the workers you plan to use. Check `command -v dsh`, `command -v kimi`, and `command -v agy` as needed in the environment your assistant uses. DeepSeek session reuse needs the default `dsh headless --json` adapter, native session records, and `--session-id`. Kimi reuse needs `--session`, tested with Kimi CLI 2.10.0.

### Start the dashboard

From the repository root, run the following command and open [127.0.0.1:3721](http://127.0.0.1:3721).

```bash
python3 cli_mesh.py serve
```

**By default, the dashboard imports local Codex and Antigravity session data.** To disable automatic sync for both clients, start it with `CLI_MESH_DISABLE_AGY_SYNC=1 python3 cli_mesh.py serve` instead. Existing records stay on disk. On macOS you can also launch `CLI Mesh.app` from the repository. Keep the app alongside the source files.

### Add the MCP server

The dashboard displays work. Your assistant starts the MCP server over standard input and output to dispatch it. Run `pwd` in the repository and replace `/absolute/path/cli-mesh` below with that directory. Merge the relevant entry into your existing settings, keeping your other servers. If your assistant cannot find Python, use the full path from `command -v python3`.

**Codex** · `~/.codex/config.toml`

```toml
[mcp_servers.cli-mesh]
command = "python3"
args = ["/absolute/path/cli-mesh/cli_mesh.py", "mcp"]
tool_timeout_sec = 7500
```

**Antigravity (AGY)** · open the raw MCP settings in `~/.gemini/config/mcp_config.json`.

```json
{
  "mcpServers": {
    "cli-mesh": {
      "command": "python3",
      "args": ["/absolute/path/cli-mesh/cli_mesh.py", "mcp"],
      "timeoutSeconds": 7500,
      "tools": {
        "wait_for_tasks": { "background": "always" }
      }
    }
  }
}
```

Reconnect the MCP server. You should see eight tools. Try this read-only prompt in a Git repository you trust.

> Use CLI Mesh to create a canvas for this conversation. Run `git status --short` with `cli=shell` in the current repository. Show me the result without changing any files.

Have the controller pass the current conversation ID and `initiator=codex` or `initiator=agy` to `create_canvas`, then reuse the returned `session_id` for subsequent tasks.

| MCP tool | Purpose |
| --- | --- |
| `create_canvas` | Group work under one conversation and optionally record the original request. |
| `dispatch_cli` | Send one task with its files, dependencies, and verification command. |
| `dispatch_batch` | Submit independent tasks together. Keep related work in one task with `steps`. |
| `wait_for_tasks` | Wait once for the accepted task IDs. The default `delta` response highlights changes and risks. Use `receipt=full` for details. |
| `get_canvas_status` | Check progress, token usage, or a handoff summary. |
| `get_node_runs` | Inspect an attempt, its output, and its logs. |
| `recheck_artifacts` | Verify existing files independently, record partial success, or check a corrected output path. |
| `recover_tasks` | Preview and resume a failed task and eligible downstream tasks. |

See the [adapter list](config/adapters.json) for DeepSeek, Kimi, AGY, Codex, Claude Code, Qwen, Gemini, and Shell. You can also [add a CLI](docs/manual.md#扩展多-cli-适配表).

## Example prompts

### Run independent changes in parallel

> Agree on the order export schema first. Use CLI Mesh to update the API, the export button, and the tests in parallel with `cli=auto`. Give each task its own files and ask each worker to run its own checks. Include a regression check in the same batch, dependent on all three tasks. Call `wait_for_tasks` once for the batch, then review the diffs and test results.

Use `parent_ids` for real dependencies. When dispatching individual tasks in parallel, set `background=true`. A failed prerequisite blocks its dependents. The dashboard keeps each attempt so you can inspect the failure before deciding whether to retry.

### Keep context across reviews

> Use `cli=kimi` and `kimi_lane=review` to summarize refund eligibility. In the same lane, review duplicate requests, retries after a timeout, and failed refunds. Flag any decisions the policy leaves open.

DeepSeek can reuse an idle session in the same controller conversation and directory with the default adapter in a shared workspace. Parallel tasks can open more sessions. Use `deepseek_fresh=true` or `kimi_fresh=true` for an independent review. Kimi can reuse a named lane across canvases in the same controller session and directory.

The default rollover thresholds are eight turns or an estimated 128,000 tokens of recent context for DeepSeek, and eight turns or 48,000 tokens for Kimi. See [DeepSeek sessions](docs/manual.md#deepseek-会话续接) and [Kimi sessions](V0.5.md) for details.

![A follow-up review reuses a Kimi session. The side panel shows the new output and usage.](docs/images/reuse.png)

### Review before applying changes

> Start from a clean Git repository. Use two `isolated` tasks to update the export fields and column labels separately. Combine their changes in an `integration` task and run a read-only check. Stop for my approval. Do not commit or push.

**The default `shared` mode edits your working directory directly.** Rejecting a task cannot undo those edits. Use the [isolated workflow](V0.3.md) when you want to approve the combined diff before applying it.

## What's new in v0.13.0

**Review results by task type.** A `discussion` returns each reviewer's final answer. For `code`, `document`, `bugfix`, and `prototype` tasks, compare the reported changes and self-tests with the file diffs and independent checks. Tasks marked `risk_level=high` stay on the review list even after checks pass.

**Distinguish a failed check from a broken check.** If the verification command times out, cannot run, or changes a declared file, Mesh pauses automatic retries and provider handoffs. Inspect the evidence first. For eligible shared tasks, run a new read-only check with `recheck_artifacts`. A partial pass leaves the issue open and dependents blocked. A full confirmation preserves the original failure in the history.

**Resume only the work that needs it.** Select **预览恢复范围** (Preview recovery) or use `recover_tasks` with `action=preview`. Confirm the list before rerunning the failed task and resuming dependents that never started. A successful task stays untouched. New DeepSeek and Codex tasks default to a 480-second idle timeout.

**Inspect each attempt.** The conversation view shows usage by turn, including conversations where the controller worked alone. Expand a turn to inspect its task graph, preview output, or follow the DeepSeek and Kimi tool timelines. The macOS launcher also has a new icon.

Upgrading from v0.12.0? Let running tasks finish, update your checkout, restart the dashboard, and reconnect MCP. Check that `recover_tasks` appears in the tool list. [Changelog](CHANGELOG.md) · [Verification and rechecks](docs/manual.md#验收异常与独立复验) · [Recovery](docs/manual.md#恢复失败节点和阻塞下游)

## Follow a conversation

Each Codex or AGY conversation normally uses one canvas. Groups are numbered by start time. Follow the arrows to identify dependencies.

- **折叠全部** (Collapse all) shows the branches and where they join. Drag the background to pan or use the minimap to jump.
- **跟随执行** (Follow execution) tracks the latest active node. **主控** (Controller) takes you back to the request.
- **定位异常** (Find issues) reveals failed or blocked work. Marking an issue resolved keeps the logs and results.
- **生成交接摘要** (Generate handoff summary) prepares a local summary when context is running low. Add any missing decisions before starting a new conversation.

![An Antigravity conversation with six task groups. One branch is blocked while another keeps running.](docs/images/overview-0.8.png)

## Token usage

Mesh handles routing, layout, grouping, and handoff summaries locally. Your controller and model workers consume tokens. The dashboard separates their usage, labels estimates, and includes cached reads in input. Cumulative usage and the latest context estimate measure different things.

Does session reuse help? In a small DeepSeek test, three checks of the same 48-line file used 46,941 tokens in fresh sessions and 32,624 in a reused session, a 30.5% drop. All six checks passed.

A separate Kimi experiment used 24 dispatches across four scenarios. Reuse helped when the worker could skip rereading a file. Short independent tasks used slightly more tokens.

| Kimi scenario, three turns per condition | Fresh sessions | Reused session | Change |
| --- | ---: | ---: | ---: |
| Check the same API file from Codex | 89,208 | 63,401 | −28.93% |
| Check the same API file from AGY | 89,395 | 63,511 | −28.95% |
| Write Python unit tests in sequence | 133,363 | 109,770 | −17.69% |
| Short independent tasks | 39,876 | 40,352 | +1.19% |
| **Total** | **351,842** | **277,034** | **−21.26%** |

Each scenario ran once. The Kimi figures cover the worker only and include cached reads. These measurements do not predict a billing reduction or compare providers. [Kimi benchmark and reproduction steps](docs/token-benchmark-0.5.md)

<details>
<summary>See the usage panel</summary>

<img src="docs/images/usage.png" width="590" alt="Token usage by controller, worker, and task, with estimates marked separately">

</details>

## Data and permissions

- Tasks, prompts, and logs are stored in `~/.cli-mesh` by default. Keep the dashboard on a trusted device and off the public internet.
- Check [adapter settings](config/adapters.json) before running tasks. Some workers can execute commands automatically. Git copies isolate files, but processes still run with your user permissions.
- With `cli=auto`, two providers may receive the task and bill for it. Kimi starts a separate session on handoff. Shared workspaces retain prior edits. Isolated retries start from the original baseline.
- Pin a worker and avoid automatic retries for actions that must happen only once, such as publishing or sending payments. Inspect the first attempt before authorizing another.

## Development

Run the test suites from the repository root. Node.js 22 or later is needed only for the frontend tests.

```bash
CLI_MESH_DISABLE_AGY_SYNC=1 python3 -B -m unittest discover -s tests -v
node --test tests/*.cjs
```

Further reading in Chinese

[Collaboration guide](docs/多CLI协作配置偏好.md) · [Manual](docs/manual.md) · [API contract](CONTRACT.md) · [Compact queries and usage](V0.4.md)

CLI Mesh is available under the [MIT License](LICENSE). Keep the copyright and license notice when redistributing it.
