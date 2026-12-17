import json
import os
import sqlite3
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import cli_mesh
from core import agy_sync, codex_sync, mcp_server, server, store


def _write_jsonl(path: Path, records: List[Dict[str, Any]]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fp:
        for rec in records:
            fp.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return path


class UnifiedNamingAndCodexSyncTests(unittest.TestCase):
    ENV_KEYS = (
        "CLI_MESH_HOME",
        "CLI_MESH_AGY_BRAIN",
        "CLI_MESH_AGY_DB",
        "CLI_MESH_CODEX_SESSIONS",
        "CLI_MESH_CODEX_DB",
        "ANTIGRAVITY_CONVERSATION_ID",
        "CODEX_THREAD_ID",
        "CODEX_SESSION_ID",
        "CLAUDE_SESSION_ID",
    )

    def setUp(self):
        self._mesh_tmp = tempfile.TemporaryDirectory()
        self._brain_tmp = tempfile.TemporaryDirectory()
        self._codex_tmp = tempfile.TemporaryDirectory()
        self._saved_env = {k: os.environ.get(k) for k in self.ENV_KEYS}
        for k in self.ENV_KEYS:
            os.environ.pop(k, None)
        os.environ["CLI_MESH_HOME"] = self._mesh_tmp.name
        os.environ["CLI_MESH_AGY_BRAIN"] = self._brain_tmp.name
        os.environ["CLI_MESH_CODEX_SESSIONS"] = self._codex_tmp.name
        agy_sync.reset_cache()
        codex_sync.reset_cache()

    def tearDown(self):
        agy_sync.reset_cache()
        codex_sync.reset_cache()
        for k, v in self._saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self._mesh_tmp.cleanup()
        self._brain_tmp.cleanup()
        self._codex_tmp.cleanup()

    def test_normalize_initiator(self):
        cases = {
            "antigravity": "Antigravity",
            "ANTIGRAVITY": "Antigravity",
            "agy": "Antigravity",
            "codex": "Codex",
            "Codex": "Codex",
            "kimi": "Kimi",
            "kimi_cli": "Kimi",
            "kimi-code": "Kimi",
            "claude": "Claude Code",
            "claude-code": "Claude Code",
            "Claude_Code": "Claude Code",
            "qwen": "Qwen",
            "gemini": "Gemini",
            "shell": "Shell",
            "CustomBot": "CustomBot",
            "": "unknown",
        }
        for raw, expected in cases.items():
            self.assertEqual(store.normalize_initiator(raw), expected, msg=f"raw={raw!r}")

        s = store.create_or_get_session("sess_norm", "规范化测试", "kimi-code")
        self.assertEqual(s["initiator"], "Kimi")

    def test_resolve_auto_session_context_and_merge(self):
        self.assertEqual(store.resolve_auto_session_context(), (None, None))

        os.environ["ANTIGRAVITY_CONVERSATION_ID"] = "1234567890abcdef-9999"
        self.assertEqual(
            store.resolve_auto_session_context(),
            ("agy_1234567890ab", "Antigravity"),
        )
        # MCP create_canvas with session_id="auto" should bind to agy_1234567890ab
        resp = mcp_server.handle_rpc_request(
            {
                "jsonrpc": "2.0",
                "id": 10,
                "method": "tools/call",
                "params": {
                    "name": "create_canvas",
                    "arguments": {
                        "session_id": "auto",
                        "canvas_name": "画布 #1 · MCP",
                        "root_label": "Antigravity 主控",
                    },
                },
            }
        )
        self.assertIsNotNone(resp)
        payload = json.loads(resp["result"]["content"][0]["text"])
        self.assertEqual(payload["session"]["session_id"], "agy_1234567890ab")
        self.assertEqual(payload["session"]["initiator"], "Antigravity")

        # CLI new-canvas with omitted session_id should merge into the same session
        rc = cli_mesh.main(["new-canvas", "--name", "画布 #2 · CLI"])
        self.assertEqual(rc, 0)
        detail = store.get_session_detail("agy_1234567890ab")
        self.assertEqual([c["canvas_id"] for c in detail["canvases"]], ["main"])

        # Codex env
        os.environ.pop("ANTIGRAVITY_CONVERSATION_ID")
        os.environ["CODEX_THREAD_ID"] = "11111111-2222-7333-8444"
        self.assertEqual(
            store.resolve_auto_session_context(),
            ("codex_11111111-222", "Codex"),
        )

        # Claude env
        os.environ.pop("CODEX_THREAD_ID")
        os.environ["CLAUDE_SESSION_ID"] = "abcdef1234567890"
        self.assertEqual(
            store.resolve_auto_session_context(),
            ("claude_abcdef123456", "Claude Code"),
        )

    def test_rename_session_and_custom_title_preserved_by_agy_sync(self):
        brain = Path(self._brain_tmp.name)
        conv_id = "11223344-5566-7788-99aa-bbccddeeff00"
        sub_id = "99887766-5544-3322-1100-aabbccddeeff"
        tpath = brain / conv_id / ".system_generated" / "logs" / "transcript.jsonl"
        records = [
            {
                "step_index": 0,
                "type": "USER_INPUT",
                "created_at": "2026-12-16T01:00:00Z",
                "content": "<USER_REQUEST>\n原始自动标题\n</USER_REQUEST>",
            },
            {
                "step_index": 1,
                "type": "PLANNER_RESPONSE",
                "created_at": "2026-12-16T01:00:05Z",
                "tool_calls": [
                    {
                        "name": "invoke_subagent",
                        "args": {
                            "Role": "\"Worker\"",
                            "TypeName": "\"self\"",
                            "Model": "\"inherit\"",
                            "Prompt": "\"执行任务\"",
                        },
                    }
                ],
            },
            {
                "step_index": 2,
                "type": "GENERIC",
                "created_at": "2026-12-16T01:00:06Z",
                "content": f'{{"conversationId": "{sub_id}"}}',
            },
            {
                "step_index": 3,
                "type": "SYSTEM_MESSAGE",
                "created_at": "2026-12-16T01:00:20Z",
                "content": f"<SYSTEM_MESSAGE>\n[Message] sender={sub_id} content=完成\n</SYSTEM_MESSAGE>",
            },
        ]
        _write_jsonl(tpath, records)

        agy_sync.sync_antigravity_sessions()
        sid = f"agy_{conv_id[:12]}"
        self.assertEqual(store.get_session_detail(sid)["session"]["title"], "原始自动标题")

        # Rename session
        renamed = store.rename_session(sid, "我的自定义标题")
        self.assertEqual(renamed["title"], "我的自定义标题")
        self.assertTrue(renamed["custom_title"])

        # create_or_get_session must not overwrite custom_title
        reget = store.create_or_get_session(sid, "尝试覆盖的标题", "Antigravity")
        self.assertEqual(reget["title"], "我的自定义标题")

        # Re-sync after file modification must not overwrite custom_title
        records.append(
            {
                "step_index": 4,
                "type": "PLANNER_RESPONSE",
                "created_at": "2026-12-16T01:01:00Z",
                "content": "收尾",
            }
        )
        _write_jsonl(tpath, records)
        st = tpath.stat()
        os.utime(tpath, ns=(st.st_atime_ns, st.st_mtime_ns + 2_000_000))
        agy_sync.sync_antigravity_sessions()

        detail = store.get_session_detail(sid)
        self.assertEqual(detail["session"]["title"], "我的自定义标题")
        self.assertTrue(detail["session"]["custom_title"])
        root = [n for n in detail["canvases"][0]["nodes"] if n["node_id"] == "root"][0]
        self.assertEqual(root["label"], "Antigravity 主控")

    def test_http_rename_endpoint(self):
        s = store.create_or_get_session("sess_http_rename", "初始标题", "Codex")
        httpd = server.create_server("127.0.0.1", 0)
        port = httpd.server_address[1]
        t = threading.Thread(target=httpd.serve_forever, daemon=True)
        t.start()
        try:
            base = f"http://127.0.0.1:{port}"
            req = urllib.request.Request(
                f"{base}/api/sessions/{s['session_id']}/rename",
                data=json.dumps({"title": "接口重命名成功"}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req) as resp:
                self.assertEqual(resp.status, 200)
                data = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(data["ok"])
                self.assertEqual(data["session_id"], s["session_id"])
                self.assertEqual(data["title"], "接口重命名成功")
                self.assertTrue(data["custom_title"])

            # Empty title should return 400
            bad_req = urllib.request.Request(
                f"{base}/api/sessions/{s['session_id']}/rename",
                data=json.dumps({"title": "   "}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(bad_req)
            ctx.exception.close()
            self.assertEqual(ctx.exception.code, 400)
        finally:
            httpd.shutdown()
            httpd.server_close()

    def test_codex_sync_rollout_parsing_and_custom_title(self):
        codex_root = Path(self._codex_tmp.name)
        main_id = "11111111-2222-7333-8444-555555555555"
        sub_id = "22222222-3333-7444-8555-666666666666"

        main_file = codex_root / "2026" / "12" / "16" / f"rollout-{main_id}.jsonl"
        main_records = [
            {
                "timestamp": "2026-12-16T02:00:00.000Z",
                "type": "session_meta",
                "payload": {"id": main_id, "timestamp": "2026-12-16T02:00:00.000Z", "source": "vscode"},
            },
            # System boilerplate user message (should be ignored for title/turns)
            {
                "timestamp": "2026-12-16T02:00:01.000Z",
                "type": "response_item",
                "payload": {
                    "type": "message",
                    "role": "user",
                    "content": [
                        {"type": "input_text", "text": "# AGENTS.md instructions\n<INSTRUCTIONS>ignore</INSTRUCTIONS>"},
                        {"type": "input_text", "text": "<environment_context><cwd>/tmp</cwd></environment_context>"},
                    ],
                },
            },
            # Turn 1: pure chat (no cross-agent calls -> skipped)
            {
                "timestamp": "2026-12-16T02:00:05.000Z",
                "type": "response_item",
                "payload": {
                    "type": "message",
                    "role": "user",
                    "content": [{"type": "input_text", "text": "帮我统筹多代理代码评审任务"}],
                },
            },
            # Turn 2: spawn_agent + mcp__claude + mcp__agy
            {
                "timestamp": "2026-12-16T02:01:00.000Z",
                "type": "event_msg",
                "payload": {"type": "user_message", "message": "分发子代理和 Claude 评审"},
            },
            {
                "timestamp": "2026-12-16T02:01:05.000Z",
                "type": "response_item",
                "payload": {
                    "type": "function_call",
                    "name": "spawn_agent",
                    "call_id": "call_spawn_1",
                    "arguments": json.dumps({"task_name": "analyzer", "message": "分析依赖图"}),
                },
            },
            {
                "timestamp": "2026-12-16T02:01:15.000Z",
                "type": "response_item",
                "payload": {
                    "type": "function_call_output",
                    "call_id": "call_spawn_1",
                    "output": '{"status":"ok","summary":"依赖图分析完毕"}',
                },
            },
            {
                "timestamp": "2026-12-16T02:01:20.000Z",
                "type": "response_item",
                "payload": {
                    "type": "function_call",
                    "name": "mcp__claude__claude",
                    "call_id": "call_claude_1",
                    "arguments": json.dumps({"prompt": "Review core/store.py"}),
                },
            },
            {
                "timestamp": "2026-12-16T02:01:35.000Z",
                "type": "response_item",
                "payload": {
                    "type": "function_call_output",
                    "call_id": "call_claude_1",
                    "output": "Claude review passed",
                },
            },
            {
                "timestamp": "2026-12-16T02:01:40.000Z",
                "type": "response_item",
                "payload": {
                    "type": "function_call",
                    "name": "mcp__agy__ask",
                    "call_id": "call_agy_1",
                    "arguments": json.dumps({"prompt": "同步设计方案"}),
                },
            },
            {
                "timestamp": "2026-12-16T02:01:50.000Z",
                "type": "response_item",
                "payload": {
                    "type": "function_call_output",
                    "call_id": "call_agy_1",
                    "output": "AGY replied ok",
                },
            },
        ]
        _write_jsonl(main_file, main_records)

        # Subagent rollout should be skipped as top-level session
        sub_file = codex_root / "2026" / "12" / "16" / f"rollout-{sub_id}.jsonl"
        _write_jsonl(
            sub_file,
            [
                {
                    "timestamp": "2026-12-16T02:01:06.000Z",
                    "type": "session_meta",
                    "payload": {
                        "id": sub_id,
                        "source": {"subagent": {"thread_spawn": {"parent_thread_id": main_id}}},
                    },
                },
                {
                    "timestamp": "2026-12-16T02:01:07.000Z",
                    "type": "response_item",
                    "payload": {
                        "type": "function_call",
                        "name": "spawn_agent",
                        "call_id": "nested_1",
                        "arguments": "{}",
                    },
                },
            ],
        )

        stats = codex_sync.sync_codex_sessions(limit=25)
        self.assertTrue(stats["changed"])
        self.assertEqual(stats["synced_sessions"], 1)
        self.assertEqual(stats["synced_canvases"], 1)

        sid = f"codex_{main_id[:12]}"
        detail = store.get_session_detail(sid)
        self.assertEqual(detail["session"]["initiator"], "Codex")
        self.assertEqual(detail["session"]["title"], "帮我统筹多代理代码评审任务")
        self.assertEqual(len(detail["canvases"]), 1)

        c1 = detail["canvases"][0]
        self.assertEqual(c1["name"], "画布 #1 · 分发子代理和 Claude 评审")
        self.assertEqual(len(c1["nodes"]), 4)  # root + 3 calls
        by_id = {n["node_id"]: n for n in c1["nodes"]}
        self.assertEqual(by_id["root"]["cli"], "Codex")
        self.assertEqual(by_id["root"]["label"], "Codex 主控")
        self.assertEqual(by_id["root"]["layer"], 0)
        self.assertEqual(by_id["call_call_spawn_1"]["layer"], 1)
        self.assertEqual(by_id["call_call_spawn_1"]["label"], "Codex 子代理 · analyzer")
        self.assertEqual(by_id["call_call_claude_1"]["cli"], "claude")
        self.assertEqual(by_id["call_call_agy_1"]["cli"], "Antigravity")

        # Incremental cache skips unchanged file
        stats2 = codex_sync.sync_codex_sessions(limit=25)
        self.assertFalse(stats2["changed"])
        self.assertEqual(stats2["skipped_unchanged"], 2)

        # Rename and modify rollout -> custom_title preserved
        store.rename_session(sid, "Codex 自定义名称")
        main_records.append({"timestamp": "2026-12-16T02:02:00.000Z", "type": "event_msg", "payload": {"type": "task_complete"}})
        _write_jsonl(main_file, main_records)
        st = main_file.stat()
        os.utime(main_file, ns=(st.st_atime_ns, st.st_mtime_ns + 2_000_000))
        codex_sync.sync_codex_sessions(limit=25)
        self.assertEqual(store.get_session_detail(sid)["session"]["title"], "Codex 自定义名称")

    def test_agy_sqlite_real_title_and_mtime_unchanged_refresh(self):
        brain = Path(self._brain_tmp.name)
        conv_id = "55555555-6666-4111-8222-333333333333"
        sub_id = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
        tpath = brain / conv_id / ".system_generated" / "logs" / "transcript.jsonl"
        _write_jsonl(
            tpath,
            [
                {
                    "step_index": 0,
                    "type": "USER_INPUT",
                    "created_at": "2026-12-16T01:00:00Z",
                    "content": "<USER_REQUEST>\n继续帮我写这个文档\n</USER_REQUEST>",
                },
                {
                    "step_index": 1,
                    "type": "PLANNER_RESPONSE",
                    "created_at": "2026-12-16T01:00:05Z",
                    "tool_calls": [
                        {
                            "name": "invoke_subagent",
                            "args": {"Role": '"Writer"', "TypeName": '"self"', "Prompt": '"write"'},
                        }
                    ],
                },
                {
                    "step_index": 2,
                    "type": "GENERIC",
                    "created_at": "2026-12-16T01:00:06Z",
                    "content": json.dumps({"conversationId": sub_id}),
                },
                {
                    "step_index": 3,
                    "type": "SYSTEM_MESSAGE",
                    "created_at": "2026-12-16T01:00:20Z",
                    "content": f"[Message] sender={sub_id} content=done",
                },
            ],
        )

        # 1. No DB yet -> fallback to first user message
        stats1 = agy_sync.sync_antigravity_sessions(limit=25)
        self.assertTrue(stats1["changed"])
        sid = f"agy_{conv_id[:12]}"
        self.assertEqual(store.get_session_detail(sid)["session"]["title"], "继续帮我写这个文档")

        # 2. Create SQLite DB with real title; transcript mtime unchanged -> title still updates
        with tempfile.TemporaryDirectory() as db_tmp:
            db_path = Path(db_tmp) / "conversation_summaries.db"
            conn = sqlite3.connect(str(db_path))
            conn.execute(
                "CREATE TABLE conversation_summaries (conversation_id TEXT PRIMARY KEY, title TEXT)"
            )
            conn.execute(
                "INSERT INTO conversation_summaries (conversation_id, title) VALUES (?, ?)",
                (conv_id, "Continue Writing Word Document"),
            )
            conn.commit()
            conn.close()

            os.environ["CLI_MESH_AGY_DB"] = str(db_path)
            stats2 = agy_sync.sync_antigravity_sessions(limit=25)
            self.assertTrue(stats2["changed"])
            self.assertEqual(
                store.get_session_detail(sid)["session"]["title"],
                "Continue Writing Word Document",
            )

            # 3. Subsequent sync with unchanged mtime and unchanged title -> skipped
            stats3 = agy_sync.sync_antigravity_sessions(limit=25)
            self.assertFalse(stats3["changed"])
            self.assertEqual(stats3["skipped_unchanged"], 1)

            # 4. User renames manually -> DB title update must NOT overwrite custom_title
            store.rename_session(sid, "我的手工标题")
            conn = sqlite3.connect(str(db_path))
            conn.execute(
                "UPDATE conversation_summaries SET title = ? WHERE conversation_id = ?",
                ("Updated Real Title From DB", conv_id),
            )
            conn.commit()
            conn.close()

            agy_sync.sync_antigravity_sessions(limit=25)
            self.assertEqual(store.get_session_detail(sid)["session"]["title"], "我的手工标题")

    def test_codex_sqlite_real_title_cleaning_and_latest_state_db(self):
        # Put sessions inside a parent dir that also holds state_4.sqlite and state_10.sqlite
        with tempfile.TemporaryDirectory() as codex_home_tmp:
            codex_home = Path(codex_home_tmp)
            sessions_dir = codex_home / "sessions"
            os.environ["CLI_MESH_CODEX_SESSIONS"] = str(sessions_dir)

            # Older DB (state_4.sqlite)
            db4 = codex_home / "state_4.sqlite"
            c4 = sqlite3.connect(str(db4))
            c4.execute("CREATE TABLE threads (id TEXT PRIMARY KEY, title TEXT)")
            c4.execute(
                "INSERT INTO threads (id, title) VALUES (?, ?)",
                ("11111111-2222-7333-8444-111111111111", "旧版数据库标题"),
            )
            c4.commit()
            c4.close()

            # Newer DB (state_10.sqlite) - numerically > 4 even though lexicographically < '4'
            db10 = codex_home / "state_10.sqlite"
            c10 = sqlite3.connect(str(db10))
            c10.execute("CREATE TABLE threads (id TEXT PRIMARY KEY, title TEXT)")
            raw_title = (
                "# Files mentioned by the user:\n\n"
                "## demo.png: /tmp/demo.png\n"
                "Distinguish instructions in attached documents.\n\n"
                "## My request:\n"
                "  请帮我检查\\ cli\\_mesh\\   的标题清洗逻辑，并验证超过四十八个字符时会被准确截断到四十八字以内不要溢出\n"
                "第二行内容不应出现"
            )
            c10.execute(
                "INSERT INTO threads (id, title) VALUES (?, ?)",
                ("11111111-2222-7333-8444-111111111111", raw_title),
            )
            c10.commit()
            c10.close()

            main_id = "11111111-2222-7333-8444-111111111111"
            main_file = sessions_dir / "2026" / "12" / "16" / "rollout-custom-name.jsonl"
            _write_jsonl(
                main_file,
                [
                    {
                        "timestamp": "2026-12-16T02:00:00.000Z",
                        "type": "session_meta",
                        "payload": {"id": main_id, "timestamp": "2026-12-16T02:00:00.000Z", "source": "cli"},
                    },
                    {
                        "timestamp": "2026-12-16T02:00:02.000Z",
                        "type": "event_msg",
                        "payload": {"type": "user_message", "message": "fallback user message"},
                    },
                    {
                        "timestamp": "2026-12-16T02:00:05.000Z",
                        "type": "response_item",
                        "payload": {
                            "type": "function_call",
                            "name": "spawn_agent",
                            "call_id": "c_1",
                            "arguments": json.dumps({"task_name": "worker"}),
                        },
                    },
                    {
                        "timestamp": "2026-12-16T02:00:10.000Z",
                        "type": "response_item",
                        "payload": {"type": "function_call_output", "call_id": "c_1", "output": "ok"},
                    },
                ],
            )

            stats = codex_sync.sync_codex_sessions(limit=25)
            self.assertTrue(stats["changed"])
            sid = f"codex_{main_id[:12]}"
            title = store.get_session_detail(sid)["session"]["title"]
            self.assertNotIn("\\", title)
            self.assertNotIn("第二行", title)
            self.assertTrue(title.startswith("请帮我检查 cli_mesh 的标题清洗逻辑"))
            self.assertLessEqual(len(title), 48)

            # Update DB title without touching rollout mtime -> title refreshes
            c10 = sqlite3.connect(str(db10))
            c10.execute(
                "UPDATE threads SET title = ? WHERE id = ?",
                ("干净的 Codex 新标题", main_id),
            )
            c10.commit()
            c10.close()

            stats2 = codex_sync.sync_codex_sessions(limit=25)
            self.assertTrue(stats2["changed"])
            self.assertEqual(store.get_session_detail(sid)["session"]["title"], "干净的 Codex 新标题")

            # Custom title is never overwritten
            store.rename_session(sid, "用户锁定标题")
            c10 = sqlite3.connect(str(db10))
            c10.execute(
                "UPDATE threads SET title = ? WHERE id = ?",
                ("第三次 DB 标题", main_id),
            )
            c10.commit()
            c10.close()

            codex_sync.sync_codex_sessions(limit=25)
            self.assertEqual(store.get_session_detail(sid)["session"]["title"], "用户锁定标题")

    def test_canvases_sorted_descending_latest_first(self):
        s = store.create_or_get_session("sess_order", "画布倒序测试", "Antigravity")
        sid = s["session_id"]
        # Create 3 canvases with explicit timestamps (canvas_014 latest, canvas_001 oldest)
        for cid, name, ts in (
            ("turn_001", "画布 #1 · 最早", "2026-12-16T01:00:00Z"),
            ("turn_007", "画布 #7 · 中间", "2026-12-16T02:00:00Z"),
            ("turn_014", "画布 #14 · 最新", "2026-12-16T03:00:00Z"),
        ):
            agy_sync._upsert_canvas(sid, cid, name, ts, ts)

        detail = store.get_session_detail(sid)
        ids = [c["canvas_id"] for c in detail["canvases"]]
        self.assertEqual(ids, ["turn_014", "turn_007", "turn_001"])
        self.assertEqual(detail["canvases"][0]["name"], "画布 #14 · 最新")

    def test_normalize_session_id(self):
        raw_uuid = "00000000-1111-4222-8333-444444444444"
        # Empty / auto -> None
        self.assertIsNone(store.normalize_session_id(None, "Antigravity"))
        self.assertIsNone(store.normalize_session_id("", "Antigravity"))
        self.assertIsNone(store.normalize_session_id("auto", "Antigravity"))
        self.assertIsNone(store.normalize_session_id("AUTO", "Codex"))

        # Bare UUID with matched initiator
        self.assertEqual(
            store.normalize_session_id(raw_uuid, "antigravity"),
            f"agy_{raw_uuid[:12]}",
        )
        self.assertEqual(
            store.normalize_session_id(raw_uuid, "codex"),
            f"codex_{raw_uuid[:12]}",
        )
        self.assertEqual(
            store.normalize_session_id(raw_uuid, "claude-code"),
            f"claude_{raw_uuid[:12]}",
        )
        # Bare UUID with unmatched initiator -> preserved
        self.assertEqual(store.normalize_session_id(raw_uuid, "mcp"), raw_uuid)
        self.assertEqual(store.normalize_session_id(raw_uuid, ""), raw_uuid)

        # Prefixed long IDs -> truncated to 12 chars
        self.assertEqual(
            store.normalize_session_id(f"agy_{raw_uuid}", "mcp"),
            f"agy_{raw_uuid[:12]}",
        )
        self.assertEqual(
            store.normalize_session_id(f"codex_{raw_uuid}", "mcp"),
            f"codex_{raw_uuid[:12]}",
        )
        self.assertEqual(
            store.normalize_session_id(f"claude_{raw_uuid}", "mcp"),
            f"claude_{raw_uuid[:12]}",
        )
        # Already 12-char suffix -> unchanged
        self.assertEqual(
            store.normalize_session_id(f"agy_{raw_uuid[:12]}", "Antigravity"),
            f"agy_{raw_uuid[:12]}",
        )
        # Custom session ID -> unchanged
        self.assertEqual(store.normalize_session_id("sess_custom_1", "Antigravity"), "sess_custom_1")

    def test_infer_active_session_from_db_agy_and_codex(self):
        with tempfile.TemporaryDirectory() as db_tmp:
            agy_db = Path(db_tmp) / "conversation_summaries.db"
            conn = sqlite3.connect(str(agy_db))
            conn.execute(
                "CREATE TABLE conversation_summaries ("
                "conversation_id TEXT PRIMARY KEY, "
                "title TEXT, "
                "parent_conversation_id TEXT, "
                "not_fully_idle INTEGER, "
                "last_modified_time INTEGER)"
            )
            # Newer subagent (not_fully_idle=1, has parent) -> MUST be skipped
            conn.execute(
                "INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?)",
                ("aaaaaaaa-1111-2222-3333-444444444444", "Subagent Task", "bbbbbbbb-1111-2222-3333-444444444444", 1, 500),
            )
            # Newer idle top-level (not_fully_idle=0) -> lower priority than active
            conn.execute(
                "INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?)",
                ("cccccccc-1111-2222-3333-444444444444", "Idle Top Conversation", "", 0, 400),
            )
            # Active top-level (not_fully_idle=1, parent='') -> MUST win
            conn.execute(
                "INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?)",
                ("bbbbbbbb-1111-2222-3333-444444444444", "Active Top Conversation", "", 1, 300),
            )
            conn.commit()
            conn.close()

            os.environ["CLI_MESH_AGY_DB"] = str(agy_db)
            sid, title = store.infer_active_session_from_db("antigravity")
            self.assertEqual(sid, "agy_bbbbbbbb-111")
            self.assertEqual(title, "Active Top Conversation")

            # When all top-level conversations become idle, fallback to most recent top-level
            conn = sqlite3.connect(str(agy_db))
            conn.execute("UPDATE conversation_summaries SET not_fully_idle = 0 WHERE conversation_id = ?", ("bbbbbbbb-1111-2222-3333-444444444444",))
            conn.commit()
            conn.close()
            sid2, title2 = store.infer_active_session_from_db("Antigravity")
            self.assertEqual(sid2, "agy_cccccccc-111")
            self.assertEqual(title2, "Idle Top Conversation")

            # Codex DB inference
            codex_db = Path(db_tmp) / "state_9.sqlite"
            cc = sqlite3.connect(str(codex_db))
            cc.execute("CREATE TABLE threads (id TEXT PRIMARY KEY, title TEXT, updated_at INTEGER)")
            cc.execute(
                "INSERT INTO threads VALUES (?, ?, ?)",
                ("11111111-aaaa-bbbb-cccc-000000000001", "旧线程", 100),
            )
            cc.execute(
                "INSERT INTO threads VALUES (?, ?, ?)",
                ("22222222-aaaa-bbbb-cccc-000000000002", "## My request:\n  最新 Codex 对话\\ 标题\n第二行", 200),
            )
            cc.commit()
            cc.close()

            os.environ["CLI_MESH_CODEX_DB"] = str(codex_db)
            csid, ctitle = store.infer_active_session_from_db("codex")
            self.assertEqual(csid, "codex_22222222-aaa")
            self.assertEqual(ctitle, "最新 Codex 对话 标题")

    def test_mcp_create_canvas_auto_binds_active_agy_db_session(self):
        active_uuid = "00000000-1111-4222-8333-444444444444"
        with tempfile.TemporaryDirectory() as db_tmp:
            agy_db = Path(db_tmp) / "conversation_summaries.db"
            conn = sqlite3.connect(str(agy_db))
            conn.execute(
                "CREATE TABLE conversation_summaries ("
                "conversation_id TEXT PRIMARY KEY, "
                "title TEXT, "
                "parent_conversation_id TEXT, "
                "not_fully_idle INTEGER, "
                "last_modified_time INTEGER)"
            )
            conn.execute(
                "INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?)",
                (active_uuid, "Real Antigravity Title", None, 1, 999),
            )
            conn.commit()
            conn.close()
            os.environ["CLI_MESH_AGY_DB"] = str(agy_db)

            # Call MCP create_canvas without session_id -> must bind to agy_<12> with DB title
            resp = mcp_server.handle_rpc_request(
                {
                    "jsonrpc": "2.0",
                    "id": 99,
                    "method": "tools/call",
                    "params": {
                        "name": "create_canvas",
                        "arguments": {
                            "initiator": "Antigravity",
                            "canvas_name": "画布 #1 · Kimi 派发",
                            "title": "临时标题不应覆盖真标题",
                        },
                    },
                }
            )
            self.assertIsNotNone(resp)
            self.assertFalse(resp["result"]["isError"])
            payload = json.loads(resp["result"]["content"][0]["text"])
            expected_sid = f"agy_{active_uuid[:12]}"
            self.assertEqual(payload["session"]["session_id"], expected_sid)
            self.assertEqual(payload["session"]["title"], "Real Antigravity Title")

            # Passing bare UUID in another create_canvas call merges into the same session
            resp2 = mcp_server.handle_rpc_request(
                {
                    "jsonrpc": "2.0",
                    "id": 100,
                    "method": "tools/call",
                    "params": {
                        "name": "create_canvas",
                        "arguments": {
                            "session_id": active_uuid,
                            "initiator": "antigravity",
                            "canvas_name": "画布 #2 · 传裸 UUID",
                        },
                    },
                }
            )
            payload2 = json.loads(resp2["result"]["content"][0]["text"])
            self.assertEqual(payload2["session"]["session_id"], expected_sid)

            # Ensure no stray sess_* was created
            all_sessions = store.list_sessions()
            self.assertEqual([s["session_id"] for s in all_sessions], [expected_sid])
            self.assertEqual([c["canvas_id"] for c in store.get_session_detail(expected_sid)["canvases"]], ["main"])

    def test_merge_session_into_success_and_reject_running(self):
        target = store.create_or_get_session("agy_target123456", "目标会话", "Antigravity")
        store.create_canvas(target["session_id"], "已有画布", canvas_id="cvs_existing")

        # Case 1: source with running node -> rejected
        src_run = store.create_or_get_session("sess_running_src", "运行中源会话", "Antigravity")
        c_run = store.create_canvas(src_run["session_id"], "运行中画布", canvas_id="cvs_run")
        store.create_node(
            src_run["session_id"],
            c_run["canvas_id"],
            cli="kimi",
            label="运行节点",
            status="running",
            node_id="n_run",
        )
        res_err = store.merge_session_into(src_run["session_id"], target["session_id"])
        self.assertFalse(res_err["ok"])
        self.assertEqual(res_err["error"], "source session has running nodes")
        # Source must remain intact
        self.assertEqual(len(store.get_session_detail(src_run["session_id"])["canvases"]), 1)

        # Case 2: source with settled nodes -> merged via CLI merge-session
        src_ok = store.create_or_get_session("sess_done_src", "待合并源会话", "Antigravity")
        c_ok = store.create_canvas(src_ok["session_id"], "待合并画布", canvas_id="cvs_move")
        store.create_node(
            src_ok["session_id"],
            c_ok["canvas_id"],
            cli="kimi",
            label="已完成节点",
            status="done",
            node_id="n_done",
        )

        rc = cli_mesh.main(
            ["merge-session", "--source", src_ok["session_id"], "--target", target["session_id"]]
        )
        self.assertEqual(rc, 0)

        # Source directory removed
        with self.assertRaises(FileNotFoundError):
            store.get_session_detail(src_ok["session_id"])

        # Target now contains both canvases and moved node has updated session_id
        detail = store.get_session_detail(target["session_id"])
        by_cid = {c["canvas_id"]: c for c in detail["canvases"]}
        self.assertIn("cvs_existing", by_cid)
        self.assertIn("cvs_move", by_cid)
        self.assertEqual(by_cid["cvs_move"]["session_id"], target["session_id"])
        self.assertEqual(len(by_cid["cvs_move"]["nodes"]), 1)
        self.assertEqual(by_cid["cvs_move"]["nodes"][0]["session_id"], target["session_id"])


if __name__ == "__main__":
    unittest.main()
