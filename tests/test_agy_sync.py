import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any, Dict, List

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core import agy_sync, runner, store


def _write_transcript(brain_dir: Path, conv_id: str, records: List[Dict[str, Any]]) -> Path:
    path = brain_dir / conv_id / ".system_generated" / "logs" / "transcript.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fp:
        for rec in records:
            fp.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return path


class AgySyncTests(unittest.TestCase):
    def setUp(self):
        self._mesh_tmp = tempfile.TemporaryDirectory()
        self._brain_tmp = tempfile.TemporaryDirectory()
        self.old_home = os.environ.get("CLI_MESH_HOME")
        self.old_brain = os.environ.get("CLI_MESH_AGY_BRAIN")
        os.environ["CLI_MESH_HOME"] = self._mesh_tmp.name
        os.environ["CLI_MESH_AGY_BRAIN"] = self._brain_tmp.name
        agy_sync.reset_cache()

    def tearDown(self):
        agy_sync.reset_cache()
        if self.old_home is None:
            os.environ.pop("CLI_MESH_HOME", None)
        else:
            os.environ["CLI_MESH_HOME"] = self.old_home
        if self.old_brain is None:
            os.environ.pop("CLI_MESH_AGY_BRAIN", None)
        else:
            os.environ["CLI_MESH_AGY_BRAIN"] = self.old_brain
        self._mesh_tmp.cleanup()
        self._brain_tmp.cleanup()

    def test_multi_turn_multi_canvas_and_skip_subagent_toplevel(self):
        brain = Path(self._brain_tmp.name)
        parent_id = "aaaaaaaa-1111-2222-3333-444444444444"
        sub1_id = "bbbbbbbb-1111-2222-3333-444444444444"
        sub2_id = "cccccccc-1111-2222-3333-444444444444"

        parent_records = [
            # Turn 1: pure chat (empty noise -> should be filtered out)
            {
                "step_index": 0,
                "type": "USER_INPUT",
                "created_at": "2026-12-16T01:00:00Z",
                "content": "<USER_REQUEST>\n帮我做一个需求结构化工具原型\n</USER_REQUEST>\n<ADDITIONAL_METADATA>\nignore\n</ADDITIONAL_METADATA>",
            },
            {
                "step_index": 1,
                "type": "PLANNER_RESPONSE",
                "created_at": "2026-12-16T01:00:05Z",
                "content": "好的，我们先讨论方案。",
            },
            # Turn 2: dispatches subagent:self + subagent:research
            {
                "step_index": 2,
                "type": "USER_INPUT",
                "created_at": "2026-12-16T01:05:00Z",
                "content": "<USER_REQUEST>\n开始搭建后端与调研接口\n</USER_REQUEST>",
            },
            {
                "step_index": 3,
                "type": "PLANNER_RESPONSE",
                "created_at": "2026-12-16T01:05:10Z",
                "tool_calls": [
                    {
                        "name": "update_focus",
                        "args": {"focus": "\"Dispatching workers\""},
                    },
                    {
                        "name": "invoke_subagent",
                        "args": {
                            "Role": "\"Core Backend Builder\"",
                            "TypeName": "\"self\"",
                            "Model": "\"inherit\"",
                            "Prompt": "\"实现核心后端接口\"",
                        },
                    },
                    {
                        "name": "invoke_subagent",
                        "args": {
                            "Role": "\"API Researcher\"",
                            "TypeName": "\"research\"",
                            "Model": "\"flash\"",
                            "Prompt": "\"调研现有代码结构\"",
                        },
                    },
                ],
            },
            {
                "step_index": 4,
                "type": "GENERIC",
                "created_at": "2026-12-16T01:05:11Z",
                "content": "OK",
            },
            {
                "step_index": 5,
                "type": "GENERIC",
                "created_at": "2026-12-16T01:05:11Z",
                "content": f'Created the following subagent:\n{{\n  "conversationId":  "{sub1_id}"\n}}',
            },
            {
                "step_index": 6,
                "type": "GENERIC",
                "created_at": "2026-12-16T01:05:12Z",
                "content": f'Created the following subagent:\n{{\n  "conversationId": "{sub2_id}"\n}}',
            },
            {
                "step_index": 7,
                "type": "SYSTEM_MESSAGE",
                "created_at": "2026-12-16T01:06:10Z",
                "content": f"<SYSTEM_MESSAGE>\n[Message] timestamp=2026-12-16T01:06:10Z sender={sub1_id} priority=MESSAGE_PRIORITY_HIGH content=后端接口已完成\n</SYSTEM_MESSAGE>",
            },
            {
                "step_index": 8,
                "type": "SYSTEM_MESSAGE",
                "created_at": "2026-12-16T01:06:20Z",
                "content": f"<SYSTEM_MESSAGE>\n[Message] timestamp=2026-12-16T01:06:20Z sender={sub2_id} priority=MESSAGE_PRIORITY_HIGH content=代码调研报告已输出\n</SYSTEM_MESSAGE>",
            },
            # Turn 3: calls codex and claude via call_mcp_tool
            {
                "step_index": 9,
                "type": "USER_INPUT",
                "created_at": "2026-12-16T01:10:00Z",
                "content": "<USER_REQUEST>\n请用 codex 和 claude 做代码评审\n</USER_REQUEST>",
            },
            {
                "step_index": 10,
                "type": "PLANNER_RESPONSE",
                "created_at": "2026-12-16T01:10:05Z",
                "tool_calls": [
                    {
                        "name": "call_mcp_tool",
                        "args": {
                            "ServerName": "\"codex\"",
                            "ToolName": "\"codex\"",
                            "Arguments": "{\"prompt\": \"Review store.py\"}",
                        },
                    },
                    {
                        "name": "call_mcp_tool",
                        "args": {
                            "ServerName": "\"claude\"",
                            "ToolName": "\"claude\"",
                            "Arguments": "{\"prompt\": \"Review server.py\"}",
                        },
                    },
                ],
            },
            {
                "step_index": 11,
                "type": "GENERIC",
                "status": "DONE",
                "created_at": "2026-12-16T01:10:25Z",
                "content": "Codex review: LGTM",
            },
            {
                "step_index": 12,
                "type": "GENERIC",
                "status": "DONE",
                "created_at": "2026-12-16T01:10:35Z",
                "content": "Claude review: No issues found",
            },
        ]

        _write_transcript(brain, parent_id, parent_records)
        # Subagent transcripts exist in brain dir too; must NOT become top-level sessions
        _write_transcript(
            brain,
            sub1_id,
            [
                {
                    "step_index": 0,
                    "type": "USER_INPUT",
                    "created_at": "2026-12-16T01:05:11Z",
                    "content": "实现核心后端接口",
                },
                {
                    "step_index": 1,
                    "type": "PLANNER_RESPONSE",
                    "created_at": "2026-12-16T01:06:00Z",
                    "tool_calls": [
                        {
                            "name": "call_mcp_tool",
                            "args": {
                                "ServerName": "\"codex\"",
                                "ToolName": "\"codex\"",
                                "Arguments": "{\"prompt\": \"nested\"}",
                            },
                        }
                    ],
                },
            ],
        )
        _write_transcript(
            brain,
            sub2_id,
            [
                {
                    "step_index": 0,
                    "type": "PLANNER_RESPONSE",
                    "created_at": "2026-12-16T01:06:15Z",
                    "content": "done",
                }
            ],
        )

        stats = agy_sync.sync_antigravity_sessions(limit=25)
        self.assertTrue(stats["changed"])
        self.assertEqual(stats["synced_sessions"], 1)
        self.assertEqual(stats["skipped_subagents"], 2)
        self.assertEqual(stats["synced_canvases"], 2)

        sessions = store.list_sessions()
        self.assertEqual(len(sessions), 1)
        s = sessions[0]
        self.assertEqual(s["session_id"], f"agy_{parent_id[:12]}")
        self.assertEqual(s["initiator"], "Antigravity")
        self.assertEqual(s["title"], "帮我做一个需求结构化工具原型")

        detail = store.get_session_detail(s["session_id"])
        self.assertEqual(len(detail["canvases"]), 2)

        # Canvases are returned in descending order (latest canvas first at index 0)
        c2, c1 = detail["canvases"]
        self.assertEqual(c1["canvas_id"], "turn_002")
        self.assertEqual(c1["name"], "画布 #1 · 开始搭建后端与调研接口")
        self.assertEqual(len(c1["nodes"]), 3)  # root + 2 subagents
        root1 = [n for n in c1["nodes"] if n["node_id"] == "root"][0]
        self.assertEqual(root1["layer"], 0)
        self.assertEqual(root1["cli"], "Antigravity")

        by_id1 = {n["node_id"]: n for n in c1["nodes"]}
        n_sub1 = by_id1[f"sub_{sub1_id[:12]}"]
        self.assertEqual(n_sub1["cli"], "subagent:self")
        self.assertEqual(n_sub1["label"], "Core Backend Builder")
        self.assertEqual(n_sub1["layer"], 1)
        self.assertEqual(n_sub1["parent_ids"], ["root"])
        self.assertEqual(n_sub1["status"], "done")
        self.assertEqual(n_sub1["duration_sec"], 60.0)
        self.assertEqual(n_sub1["agent_phase"], "returned")
        logs1 = store.read_logs(s["session_id"], c1["canvas_id"], n_sub1["node_id"])
        self.assertIn("后端接口已完成", logs1["log"])

        n_sub2 = by_id1[f"sub_{sub2_id[:12]}"]
        self.assertEqual(n_sub2["cli"], "subagent:research")
        self.assertEqual(n_sub2["label"], "API Researcher")
        self.assertEqual(n_sub2["status"], "done")

        self.assertEqual(c2["canvas_id"], "turn_003")
        self.assertEqual(c2["name"], "画布 #2 · 请用 codex 和 claude 做代码评审")
        clis2 = {n["cli"] for n in c2["nodes"]}
        self.assertEqual(clis2, {"Antigravity", "codex", "claude"})

    def test_idempotent_sync_and_preserve_pinned(self):
        brain = Path(self._brain_tmp.name)
        parent_id = "dddddddd-1111-2222-3333-444444444444"
        sub_id = "eeeeeeee-1111-2222-3333-444444444444"

        records = [
            {
                "step_index": 0,
                "type": "USER_INPUT",
                "created_at": "2026-12-16T02:00:00Z",
                "content": "<USER_REQUEST>\n幂等与置顶测试任务\n</USER_REQUEST>",
            },
            {
                "step_index": 1,
                "type": "PLANNER_RESPONSE",
                "created_at": "2026-12-16T02:00:05Z",
                "tool_calls": [
                    {
                        "name": "invoke_subagent",
                        "args": {
                            "Role": "\"Worker A\"",
                            "TypeName": "\"browser\"",
                            "Model": "\"flash\"",
                            "Prompt": "\"打开页面检查\"",
                        },
                    }
                ],
            },
            {
                "step_index": 2,
                "type": "GENERIC",
                "created_at": "2026-12-16T02:00:06Z",
                "content": f'Created the following subagent:\n{{\n  "conversationId": "{sub_id}"\n}}',
            },
            {
                "step_index": 3,
                "type": "SYSTEM_MESSAGE",
                "created_at": "2026-12-16T02:00:30Z",
                "content": f"<SYSTEM_MESSAGE>\n[Message] sender={sub_id} content=页面检查完毕\n</SYSTEM_MESSAGE>",
            },
        ]
        tpath = _write_transcript(brain, parent_id, records)

        # First sync
        s1 = agy_sync.sync_antigravity_sessions()
        self.assertTrue(s1["changed"])
        sid = f"agy_{parent_id[:12]}"

        # User pins the session
        store.toggle_pin(sid, True)

        # Second sync without file change -> skipped_unchanged
        s2 = agy_sync.sync_antigravity_sessions()
        self.assertFalse(s2["changed"])
        self.assertEqual(s2["skipped_unchanged"], 1)

        # Modify transcript (append new turn) -> re-sync should preserve pinned=True and keep node count clean
        records.append(
            {
                "step_index": 4,
                "type": "PLANNER_RESPONSE",
                "created_at": "2026-12-16T02:01:00Z",
                "content": "全部完成了。",
            }
        )
        _write_transcript(brain, parent_id, records)
        # Ensure mtime_ns strictly advances
        st = tpath.stat()
        os.utime(tpath, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))

        s3 = agy_sync.sync_antigravity_sessions()
        self.assertEqual(s3["synced_sessions"], 1)
        detail = store.get_session_detail(sid)
        self.assertTrue(detail["session"]["pinned"])
        self.assertEqual(len(detail["canvases"]), 1)
        self.assertEqual(len(detail["canvases"][0]["nodes"]), 2)

    def test_status_transition_running_to_done(self):
        brain = Path(self._brain_tmp.name)
        parent_id = "ffffffff-1111-2222-3333-444444444444"
        sub_id = "11111111-aaaa-bbbb-cccc-222222222222"

        records = [
            {
                "step_index": 0,
                "type": "USER_INPUT",
                "created_at": "2026-12-16T03:00:00Z",
                "content": "<USER_REQUEST>\n状态流转测试\n</USER_REQUEST>",
            },
            {
                "step_index": 1,
                "type": "PLANNER_RESPONSE",
                "created_at": "2026-12-16T03:00:02Z",
                "tool_calls": [
                    {
                        "name": "invoke_subagent",
                        "args": {
                            "Role": "\"Async Runner\"",
                            "TypeName": "\"self\"",
                            "Model": "\"inherit\"",
                            "Prompt": "\"跑测试\"",
                        },
                    }
                ],
            },
            {
                "step_index": 2,
                "type": "GENERIC",
                "created_at": "2026-12-16T03:00:03Z",
                "content": f'Created the following subagent:\n{{\n  "conversationId": "{sub_id}"\n}}',
            },
        ]
        parent_path = _write_transcript(brain, parent_id, records)
        sub_path = _write_transcript(
            brain,
            sub_id,
            [
                {
                    "step_index": 0,
                    "type": "PLANNER_RESPONSE",
                    "created_at": "2026-12-16T03:00:10Z",
                    "content": "正在执行中...",
                }
            ],
        )

        # Subagent transcript was just updated (within 120s) -> status must be running
        now = time.time()
        agy_sync.sync_antigravity_sessions(now_ts=now)
        sid = f"agy_{parent_id[:12]}"
        node_id = f"sub_{sub_id[:12]}"
        n_before = store.get_node(sid, "turn_001", node_id)
        self.assertEqual(n_before["status"], "running")

        # Simulate > 120s elapsed without SYSTEM_MESSAGE, a planner note alone cannot confirm a return
        s_timeout = agy_sync.sync_antigravity_sessions(now_ts=now + 200)
        self.assertTrue(s_timeout["changed"])
        n_mid = store.get_node(sid, "turn_001", node_id)
        self.assertEqual(n_mid["status"], "unknown")
        self.assertIsNone(n_mid["duration_sec"])
        self.assertEqual(n_mid["agent_phase"], "unknown")

        # Now parent receives SYSTEM_MESSAGE -> done, and output.log updated with reply body
        records.append(
            {
                "step_index": 3,
                "type": "SYSTEM_MESSAGE",
                "created_at": "2026-12-16T03:01:00Z",
                "content": f"<SYSTEM_MESSAGE>\n[Message] sender={sub_id} content=全部测试通过\n</SYSTEM_MESSAGE>",
            }
        )
        _write_transcript(brain, parent_id, records)
        st = parent_path.stat()
        os.utime(parent_path, ns=(st.st_atime_ns, st.st_mtime_ns + 2_000_000))
        _ = sub_path

        s_done = agy_sync.sync_antigravity_sessions(now_ts=now + 210)
        self.assertTrue(s_done["changed"])
        n_after = store.get_node(sid, "turn_001", node_id)
        self.assertEqual(n_after["status"], "done")
        logs = store.read_logs(sid, "turn_001", node_id)
        self.assertIn("全部测试通过", logs["log"])

    def test_display_adapter_colors_include_antigravity_and_subagents(self):
        display = runner.load_display_adapters()
        for key in ("Antigravity", "subagent:self", "subagent:research", "subagent:browser"):
            self.assertIn(key, display)
            self.assertRegex(display[key]["color"], r"^#[0-9a-fA-F]{6}$")


if __name__ == "__main__":
    unittest.main()
