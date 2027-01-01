#!/usr/bin/env python3
"""CLI Mesh command-line entrypoint (pure Python 3 standard library)."""

from __future__ import annotations

import argparse
import json
import sys
from typing import List, Optional

from core import agy_sync, codex_sync, control, mcp_server, runner, server, store


def _split_csv(values: Optional[List[str]]) -> List[str]:
    if not values:
        return []
    out: List[str] = []
    for item in values:
        for part in item.split(","):
            s = part.strip()
            if s:
                out.append(s)
    return out


def _print_json(data: object) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


def cmd_new_canvas(args: argparse.Namespace) -> int:
    raw_sid = (args.session_id or "").strip()
    raw_init = (args.initiator or "").strip()
    inferred_title: Optional[str] = None
    if raw_sid and raw_sid.lower() != "auto":
        initiator = store.normalize_initiator(raw_init or "cli")
        sid = store.normalize_session_id(raw_sid, initiator)
    else:
        auto_sid, auto_init = store.resolve_auto_session_context(raw_init)
        if raw_init and raw_init.lower() != "cli":
            initiator = store.normalize_initiator(raw_init)
        else:
            initiator = store.normalize_initiator(auto_init or raw_init or "cli")
        sid = auto_sid or None
        if not sid:
            inferred_sid, inferred_title = store.infer_active_session_from_db(initiator)
            if inferred_sid:
                sid = inferred_sid

    if sid and sid.startswith(("codex_", "agy_")) and not inferred_title and not args.title:
        inferred_title = store.lookup_client_title(sid)
    session_title = inferred_title if inferred_title else (args.title or args.name)
    session = store.create_or_get_session(
        session_id=sid,
        title=session_title,
        initiator=initiator,
    )
    canvas = store.open_board(session, args.name, args.canvas_id)
    result = {"session": session, "canvas": canvas}
    if args.root_label:
        root_node = store.create_node(
            session_id=session["session_id"],
            canvas_id=canvas["canvas_id"],
            parent_ids=[],
            cli=store.normalize_initiator(args.root_cli or session["initiator"]),
            label=args.root_label,
            prompt=args.root_prompt or "",
            command="",
            cwd=args.cwd or "",
            layer=0,
            status=args.root_status,
            node_id=args.root_node_id, reuse_root=canvas["canvas_id"] == "main",
        )
        result["root_node"] = control.receipt(root_node, "compact")
    _print_json(result)
    return 0


def _compact(data):
    print(json.dumps(data, ensure_ascii=False, separators=(",", ":")))


def cmd_status(args):
    _compact(control.status(vars(args)))
    return 0


def cmd_batch(args):
    from core import batch
    try:
        if args.file == "-":
            payload = json.load(sys.stdin)
        else:
            with open(args.file, encoding="utf-8") as source:
                payload = json.load(source)
    except OSError as exc:
        raise ValueError(str(exc)) from exc
    result = batch.dispatch(payload)
    _compact(result)
    return 0 if result["ok"] else 1


def cmd_wait(args):
    _compact(control.wait_for_tasks(vars(args)))
    return 0


def cmd_runs(args):
    _compact(control.runs(vars(args)))
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    parent_ids = _split_csv(args.parent)
    artifacts = _split_csv(args.artifacts)
    node = runner.run_node(
        session_id=args.session_id,
        canvas_id=store.dispatch_canvas_id(args.session_id, args.canvas_id),
        cli=args.cli,
        label=args.label or args.cli,
        prompt=args.prompt,
        steps=args.step,
        parent_ids=parent_ids,
        cwd=args.cwd,
        layer=args.layer,
        node_id=args.node_id,
        artifacts=artifacts,
        timeout=args.timeout,
        kimi_lane=args.kimi_lane, kimi_fresh=args.kimi_fresh,
        deepseek_lane=args.deepseek_lane, deepseek_fresh=args.deepseek_fresh,
        idle_timeout=args.idle_timeout,
        background=args.background,
        max_retries=args.max_retries,
        verify_cmd=args.verify_cmd, task_type=args.task_type, risk_level=args.risk_level,
        allow_overlap=args.allow_overlap,
        workspace_mode=args.workspace_mode,
        require_review=args.require_review,
    )
    _compact(control.receipt(node, args.view))
    return 0 if node.get("status") in ("done", "queued", "running", "review") else 1


def cmd_recheck(args):
    from core import recheck
    data = dict(vars(args))
    if args.paths is not None:
        data["paths"] = json.loads(args.paths)
    handler = recheck.verify if args.action == "verify" else recheck.process
    result = handler(args.session_id, args.canvas_id, args.node_id, data)
    _compact(result)
    return int(args.action == "verify" and result.get("proof_status") != "done")


def cmd_decide(args: argparse.Namespace) -> int:
    from core import review

    node = review.decide(
        args.session_id,
        args.canvas_id,
        args.node_id,
        args.run_id,
        args.action,
        args.reason,
    )
    _compact(control.receipt(node, "result"))
    return 0


def cmd_record_node(args: argparse.Namespace) -> int:
    args.canvas_id = store.dispatch_canvas_id(args.session_id, args.canvas_id)
    parent_ids = _split_csv(args.parent)
    artifacts = _split_csv(args.artifacts)
    node = store.create_node(
        session_id=args.session_id,
        canvas_id=args.canvas_id,
        parent_ids=parent_ids,
        cli=args.cli,
        label=args.label or args.cli,
        prompt=args.prompt or "",
        command=args.command or "",
        cwd=args.cwd or "",
        layer=args.layer,
        status=args.status,
        node_id=args.node_id,
        artifacts=artifacts,
    )
    if args.log:
        for line in args.log.splitlines():
            store.append_log(args.session_id, args.canvas_id, node["node_id"], line)
        node = store.get_node(args.session_id, args.canvas_id, node["node_id"])
    _print_json(node)
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    server.serve_forever(host=args.host, port=args.port)
    return 0


def cmd_gc(args: argparse.Namespace) -> int:
    stats = store.gc(days=args.days, max_canvases=args.max_canvases, mode=args.mode)
    _print_json(stats)
    return 0


def cmd_mcp(_args: argparse.Namespace) -> int:
    mcp_server.run_stdio_server()
    return 0


def cmd_sync_agy(args: argparse.Namespace) -> int:
    stats = agy_sync.sync_antigravity_sessions(limit=args.limit)
    _print_json(stats)
    return 0


def cmd_sync_all(args: argparse.Namespace) -> int:
    agy_stats = agy_sync.sync_antigravity_sessions(limit=args.limit)
    codex_stats = codex_sync.sync_codex_sessions(limit=args.limit)
    merged = {
        "ok": bool(agy_stats.get("ok", True) and codex_stats.get("ok", True)),
        "changed": bool(agy_stats.get("changed") or codex_stats.get("changed")),
        "antigravity": agy_stats,
        "codex": codex_stats,
    }
    _print_json(merged)
    return 0


def cmd_merge_session(args: argparse.Namespace) -> int:
    stats = store.merge_session_into(args.source, args.target)
    _print_json(stats)
    return 0 if stats.get("ok") else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cli_mesh.py", description="CLI Mesh local orchestration and telemetry tool"
    )
    sub = parser.add_subparsers(dest="subcommand", required=True)

    # new-canvas
    p_nc = sub.add_parser(
        "new-canvas", help="Create/reuse a session and create a canvas (optional root node)"
    )
    p_nc.add_argument(
        "--session-id",
        "--session",
        dest="session_id",
        default=None,
        help="Session ID (auto-generated or inferred if omitted/'auto')",
    )
    p_nc.add_argument("--title", default="", help="Session title")
    p_nc.add_argument("--initiator", default="cli", help="Session initiator (e.g. claude, codex)")
    p_nc.add_argument("--name", default="", help="Canvas name")
    p_nc.add_argument("--canvas-id", default=None, help="Canvas ID (Codex/AGY default: main)")
    p_nc.add_argument("--root-label", default=None, help="If set, create a layer=0 root node")
    p_nc.add_argument("--root-prompt", default="", help="Prompt/description for root node")
    p_nc.add_argument("--root-cli", default=None, help="CLI tag for root node (defaults to initiator)")
    p_nc.add_argument("--root-status", default="done", choices=["queued", "running", "done", "failed"])
    p_nc.add_argument("--root-node-id", default="root", help="Node ID for root node")
    p_nc.add_argument("--cwd", default="", help="Working directory for root node")
    p_nc.set_defaults(func=cmd_new_canvas)

    # run
    p_run = sub.add_parser(
        "run",
        help="Run an external CLI adapter and record output",
        description="默认连续复用同对话同目录会话；并行任务分流用 --background（或显式不同工作线），"
        "单上游依赖用 --parent 续接。",
    )
    p_run.add_argument("--session-id", required=True)
    p_run.add_argument("--canvas-id", help="Codex/AGY default: main")
    p_run.add_argument("--cli", default="auto", help="auto (default): DeepSeek then Kimi, or pin deepseek/kimi/agy/codex/shell")
    p_run.add_argument("--label", default="", help="Display label for the node")
    p_run.add_argument("--prompt", required=True, help="Prompt or shell command")
    p_run.add_argument("--step", action="append", help="Repeat for steps within one model task")
    p_run.add_argument("--parent", action="append", default=[], help="Parent node ID(s), comma-separated")
    p_run.add_argument("--artifacts", action="append", default=[], help="Artifact path(s), comma-separated")
    p_run.add_argument("--timeout", type=int, default=None, help="Total runtime timeout in seconds (adapter default, 0 disables)")
    group = p_run.add_mutually_exclusive_group()
    group.add_argument("--kimi-lane", help="Named Kimi session for sequential jobs")
    group.add_argument("--kimi-fresh", action="store_true", help="Do not read or update any shared Kimi session")
    group.add_argument("--deepseek-lane", help="Preferred DeepSeek lane (busy lanes branch immediately)")
    group.add_argument("--deepseek-fresh", action="store_true", help="Do not read or update any shared DeepSeek session")
    p_run.add_argument("--idle-timeout", type=int, default=None, help="Idle no-output timeout in seconds (adapter default, 0 disables)")
    p_run.add_argument("--background", action="store_true", help="Run asynchronously and return after the node is accepted")
    p_run.add_argument("--max-retries", type=int, choices=range(3), default=0, help="Maximum retries after failure (0-2, default 0)")
    from core import delivery
    p_run.add_argument("--task-type", choices=delivery.TYPES)
    p_run.add_argument("--risk-level", choices=delivery.RISKS)
    p_run.add_argument("--verify-cmd", default=None, help="Optional shell command for acceptance verification")
    p_run.add_argument("--allow-overlap", action="store_true", help="Allow parallel modification of declared artifacts")
    p_run.add_argument("--cwd", default=None, help="Working directory")
    p_run.add_argument("--layer", type=int, default=None, help="Explicit layer override")
    p_run.add_argument("--node-id", default=None, help="Explicit node ID")
    p_run.add_argument("--workspace-mode", choices=["shared", "isolated", "integration"], default="shared")
    p_run.add_argument("--require-review", action="store_true", default=False)
    p_run.add_argument("--view", choices=control.VIEWS, default="result")
    p_run.set_defaults(func=cmd_run)

    status = sub.add_parser("status", help="Check, wait for, or measure controller tasks")
    status.add_argument("--session-id", required=True)
    status.add_argument("--canvas-id")
    status.add_argument("--node-id", dest="node_ids", action="append", default=[])
    status.add_argument("--wait-seconds", type=int, default=0)
    status.add_argument("--since")
    status.add_argument("--view", choices=(*control.VIEWS, "usage"), default="compact")
    status.set_defaults(func=cmd_status)

    batch = sub.add_parser("batch", help="Submit a background task graph")
    batch.add_argument("--file", required=True, help="Batch JSON file, or - for stdin")
    batch.set_defaults(func=cmd_batch)

    wait = sub.add_parser("wait", help="Wait once for the batch or an actionable interruption")
    wait.add_argument("--session-id", required=True)
    wait.add_argument("--canvas-id", required=True)
    wait.add_argument("--node-id", dest="node_ids", action="append", required=True)
    wait.add_argument("--timeout-seconds", type=int, default=540)
    wait.add_argument("--receipt", choices=control.brief.RECEIPTS, default="delta")
    wait.set_defaults(func=cmd_wait)

    runs = sub.add_parser("runs", help="List attempts or request logs for one run")
    for key in ("session", "canvas", "node"):
        runs.add_argument(f"--{key}-id", required=True)
    runs.add_argument("--run-id")
    runs.add_argument("--tail", type=int)
    runs.add_argument("--view", choices=(*control.VIEWS, "delivery"), default="compact")
    runs.set_defaults(func=cmd_runs)

    check = sub.add_parser("recheck", help="Check existing artifacts without rerunning the original job")
    for name in ("session-id", "canvas-id", "node-id", "run-id"):
        check.add_argument("--" + name, required=True)
    check.add_argument("--action", choices=("preview", "verify", "partial", "confirm"), default="preview")
    check.add_argument("--verify-cmd", help="New read-only check for the existing files")
    check.add_argument("--fingerprint", help="Evidence fingerprint from preview")
    check.add_argument("--paths", help="JSON object mapping each missing path to a verified alternative")
    check.add_argument("--reason")
    check.set_defaults(func=cmd_recheck)

    # decide
    p_decide = sub.add_parser("decide", help="Approve or reject a node run")
    p_decide.add_argument("--session-id", required=True)
    p_decide.add_argument("--canvas-id", required=True)
    p_decide.add_argument("--node-id", required=True)
    p_decide.add_argument("--run-id", required=True)
    p_decide.add_argument("--action", required=True, choices=["approve", "reject"])
    p_decide.add_argument("--reason", default="")
    p_decide.set_defaults(func=cmd_decide)

    # record-node
    p_rec = sub.add_parser("record-node", help="Record a non-executed node (e.g. initiator or review)")
    p_rec.add_argument("--session-id", required=True)
    p_rec.add_argument("--canvas-id", help="Codex/AGY default: main")
    p_rec.add_argument("--cli", default="initiator")
    p_rec.add_argument("--label", required=True)
    p_rec.add_argument("--prompt", default="")
    p_rec.add_argument("--command", default="")
    p_rec.add_argument("--parent", action="append", default=[], help="Parent node ID(s), comma-separated")
    p_rec.add_argument("--status", default="done", choices=["queued", "running", "done", "failed"])
    p_rec.add_argument("--log", default="", help="Optional log text to append")
    p_rec.add_argument("--artifacts", action="append", default=[], help="Artifact path(s), comma-separated")
    p_rec.add_argument("--cwd", default="")
    p_rec.add_argument("--layer", type=int, default=None)
    p_rec.add_argument("--node-id", default=None)
    p_rec.set_defaults(func=cmd_record_node)

    # serve
    p_srv = sub.add_parser("serve", help="Start local HTTP + SSE server")
    p_srv.add_argument("--host", default="127.0.0.1")
    p_srv.add_argument("--port", type=int, default=3721)
    p_srv.set_defaults(func=cmd_serve)

    # gc
    p_gc = sub.add_parser("gc", help="Run garbage collection on expired canvases")
    p_gc.add_argument("--days", type=int, default=30)
    p_gc.add_argument("--max-canvases", type=int, default=200)
    p_gc.add_argument("--mode", default="prune_logs", choices=["prune_logs", "delete_all"])
    p_gc.set_defaults(func=cmd_gc)

    # mcp
    p_mcp = sub.add_parser("mcp", help="Start stdio JSON-RPC 2.0 MCP server")
    p_mcp.set_defaults(func=cmd_mcp)

    # sync-agy
    p_agy = sub.add_parser(
        "sync-agy",
        help="Sync Antigravity built-in subagents and MCP CLI calls into CLI Mesh",
    )
    p_agy.add_argument(
        "--limit",
        type=int,
        default=25,
        help="Max recent active Antigravity conversations to scan (default: 25)",
    )
    p_agy.set_defaults(func=cmd_sync_agy)

    # sync-all
    p_all = sub.add_parser(
        "sync-all",
        help="Sync both Antigravity and Codex local sessions into CLI Mesh",
    )
    p_all.add_argument(
        "--limit",
        type=int,
        default=25,
        help="Max recent sessions per source to scan (default: 25)",
    )
    p_all.set_defaults(func=cmd_sync_all)

    # merge-session
    p_merge = sub.add_parser(
        "merge-session",
        help="Merge all canvases from source session into target session",
    )
    p_merge.add_argument("--source", required=True, help="Source session ID")
    p_merge.add_argument("--target", required=True, help="Target session ID")
    p_merge.set_defaults(func=cmd_merge_session)

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (ValueError, FileNotFoundError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
