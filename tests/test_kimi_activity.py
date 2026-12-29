"""Kimi drawer reconstruction uses tool metadata only, scoped to one attempt."""
import hashlib
import json
import os
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from core import history, kimi_activity, store


class KimiActivityTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        env = patch.dict(os.environ, CLI_MESH_HOME=str(self.root / "mesh"),
                         CLI_MESH_KIMI_SESSIONS=str(self.root / "sessions"))
        env.start()
        self.addCleanup(env.stop)
        self.key = ("sandbox", "main", "node")
        store.create_or_get_session("sandbox", "测试", "shell")
        store.create_canvas("sandbox", "测试", canvas_id="main")
        store.create_node(*self.key[:2], node_id="node", label="测试", cli="kimi",
                          cwd=str(self.root), prompt="test", status="running", command="kimi",
                          parent_ids=[])
        self.sid = "session_00000000-0000-0000-0000-000000000001"
        self.now = time.time_ns() // 1_000_000
        self.session = dict(mode="fresh", turn=1, id="",
                            prompt_sha256=hashlib.sha256(b"test").hexdigest())
        store.update_node(*self.key, run_id="attempt1", attempt=1, started_at=self.iso(0),
                          kimi_session=self.session)
        store.append_log(*self.key, "RAW OUTPUT")
        self.wire = self.create_wire(self.sid)
        self.prompt(0)

    def iso(self, delta):
        return datetime.fromtimestamp((self.now + delta)/1000, timezone.utc).isoformat()

    def create_wire(self, sid):
        d = self.root / "sessions" / "wd" / sid
        (d / "agents/main").mkdir(parents=True)
        (d / "state.json").write_text(json.dumps(dict(id=sid, cwd=str(self.root))))
        return d / "agents/main/wire.jsonl"

    def record(self, event):
        with self.wire.open("a") as f:
            f.write(json.dumps(event) + "\n")

    def prompt(self, turn, delta=0, text="test"):
        self.record(dict(type="turn.prompt", turnId=turn, time=self.now + delta,
                         input=[dict(type="text", text=text)]))

    def call(self, key, name, args, delta=50, turn=0):
        self.record(dict(type="context.append_loop_event", time=self.now + delta, agentId="main",
                         event=dict(type="tool.call", turnId=str(turn), toolCallId=key,
                                    name=name, args=args, argsRaw="PRIVATE")))

    def result(self, key, **result):
        self.record(dict(type="context.append_loop_event", time=self.now + 200, agentId="main",
                         event=dict(type="tool.result", toolCallId=key,
                                    result=dict(output="PRIVATE", **result))))

    def read(self):
        return kimi_activity.for_drawer(history.read_logs(*self.key, "attempt1"), "attempt1")

    def test_fresh_handoff_tool_pairing_live_append_and_privacy(self):
        self.record(dict(type="context.append_loop_event", time=self.now,
                         event=dict(type="content.part", text="PRIVATE")))
        self.call("a", "Bash", dict(command="node --check PRIVATE.js"))
        self.call("b", "Read", dict(path="/Users/PRIVATE/src/core.js"))
        self.assertIn("#1 bash 调用 - · 检查 JavaScript 语法", self.read())
        self.result("b", durationMs=14)
        self.result("a", isError=True, durationMs=130)
        with self.wire.open("ab") as f:
            f.write(b'{"type":"context.app')
        log = self.read()
        stamp = time.strftime("%H:%M:%S", time.localtime((self.now+50)/1000))
        self.assertIn(f"{stamp} #1 bash 失败 130ms", log)
        self.assertIn("#2 read 未知 14ms · 读取文件 · core.js", log)
        self.assertNotIn("PRIVATE", log)
        self.assertEqual(store.read_logs(*self.key)["log"].strip(), "RAW OUTPUT")

    def test_no_mixed_session_or_turn(self):
        self.call("a", "Read", dict(path="first.js"))
        self.prompt(1, 3000)
        self.call("b", "Read", dict(path="second.js"), 3500, 1)
        self.assertNotIn("second.js", self.read())
        self.session.update(id=self.sid, mode="reused", turn=2)
        store.update_node(*self.key, kimi_session=self.session, started_at=self.iso(3000),
                          ended_at=self.iso(4000), status="done")
        self.call("c", "Read", dict(path="late.js"), 5500, 1)
        self.assertIn("second.js", self.read())
        self.assertNotIn("first.js", self.read())
        self.assertNotIn("late.js", self.read())
        history.archive(*self.key)
        store.update_node(*self.key, run_id="attempt2", cli="deepseek")
        self.assertIn("second.js", self.read())
        self.assertIsNone(kimi_activity.for_drawer(store.read_logs(*self.key), "attempt2"))

    def test_ambiguous_missing_mismatched_and_pruned(self):
        self.call("a", "Bash", dict(command="git status"))
        other = self.create_wire(self.sid[:-1]+"2")
        other.write_bytes(self.wire.read_bytes())
        self.assertIsNone(self.read())
        other.write_text("not-json\n")
        self.assertIn("Git", self.read())
        self.assertIsNone(kimi_activity.for_drawer(dict(store.read_logs(*self.key), log_pruned=True), "attempt1"))
        self.assertIsNone(kimi_activity.for_drawer(store.read_logs(*self.key), "../"))
        store.update_node(*self.key, kimi_session=dict(self.session, prompt_sha256="wrong"))
        self.assertIsNone(self.read())
        store.update_node(*self.key, kimi_session=dict(self.session, id=self.sid), cwd=str(self.root/"other"))
        self.assertIsNone(self.read())

    def test_consecutive_and_redaction(self):
        for i in range(3):
            self.call(str(i), "Bash", dict(command="python3 build_review_view.py", timeout=10+i))
            self.result(str(i), isError=False)
        self.call("s", "Read", dict(path="/PRIVATE/.env"))
        self.call("t", "Shell", dict(command="cat PRIVATE", description="api_key=PRIVATE"))
        rows = self.read()
        self.assertIn("连续相同 3 次 · 构建并排评审页", rows)
        self.assertIn("成功 150ms", rows)
        self.assertNotIn("PRIVATE", rows)
        self.assertNotIn(".env", rows)

    def test_common_browser_tasks_inferred_without_descriptions(self):
        for command, label in [
            ("node --check app.js", "检查 JavaScript 语法"),
            ("chrome --headless --remote-debugging-port=9333", "启动无头浏览器"),
            ("page.goto(url); page.on('pageerror', capture)", "加载原型，检查页面错误"),
            ("playwright test settings-history.spec.js", "测试设置及历史记录功能"),
            ("playwright test trash-restore.spec.js", "测试回收站恢复流程"),
            ("playwright test retest-controlled-restore.js", "重新验证受控恢复流程"),
            ("playwright test debug-restore-draft-right-rail.js", "调试恢复草稿及右侧面板"),
            ("node verify_review_page.cjs", "测试评审页双向联动"),
            ("python3 -c 'print(42)'", "运行 Python 脚本"),
        ]:
            self.assertEqual(kimi_activity._shell(command), label)
