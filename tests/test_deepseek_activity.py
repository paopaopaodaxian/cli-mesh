import json
import unittest
from unittest.mock import patch

from pathlib import Path
from tempfile import TemporaryDirectory
from core import deepseek_activity as native
from core.deepseek import Stream
from core.usage import Meter


class ActivityTests(unittest.TestCase):
    def setUp(self):
        self.stream = Stream()

    def call(self, key, tool="bash", **args):
        return self.stream.feed(json.dumps(dict(type="tool_call", callId=key, tool=tool, input=args)))

    def result(self, key, status):
        return self.stream.feed(json.dumps(dict(type="tool_result", callId=key, status=status,
                                                result="PRIVATE RESULT", error="PRIVATE ERROR")))

    @patch("core.deepseek.time.monotonic", side_effect=[40, 41, 41.125, 42.5, 43])
    def test_interleaved_tools(self, clock):
        first = self.call("a", command="PRIVATE", description="运行交互测试")
        self.assertIn("#1 bash 调用 - · 运行交互测试", first)
        self.assertNotIn("PRIVATE", first)
        second = self.call("b", "read", file_path="/Users/PRIVATE/work/index.html")
        self.assertIn("读取文件 · index.html", second)
        self.assertNotIn("PRIVATE", second)
        fail = self.result("b", "error")
        self.assertIn("#2 read 失败 125ms", fail)
        self.assertNotIn("PRIVATE", fail)
        self.assertIn("#1 bash 成功 2500ms", self.result("a", "completed"))
        self.assertIsNone(self.result("a", "completed"))
        self.assertFalse(self.stream.error)

    def test_local_labels_do_not_inflate_estimates(self):
        meter = Meter("deepseek", "")
        meter.observe(self.call("a", command="id", description="检查当前用户"))
        meter.observe(self.result("a", "completed"))
        self.assertEqual(meter.output_bytes, len("[DeepSeek] bash\n"))

    def test_streak_checks_actual_command_without_persisting_it(self):
        for i in range(10):
            self.assertNotIn("连续", self.call(str(i), command=f"command {i}", description="检查"))
        for i in range(1, 5):
            line = self.call(str(i), command="private command", description=f"校验 {i}", timeout=i)
            self.assertEqual("连续相同" in line, i >= 3)
            self.assertNotIn("private", line)
            self.assertEqual("连续相同" in self.result(str(i), "completed"), i >= 3)
        self.call("x", "read", file_path="a")
        self.assertNotIn("连续", self.call("y", command="private command"))
        for _ in range(4):
            self.assertNotIn("连续", self.call("z", description="相同标题"))

    def test_redaction_and_malformed_events(self):
        for desc in ("Bearer PRIVATE", "x\nPRIVATE", "api_key=PRIVATE", "cat PRIVATE", "CLI_MESH_REPORT PRIVATE"):
            self.assertNotIn("PRIVATE", self.call("x", command="cat PRIVATE", description=desc))
        self.assertNotIn("PRIVATE", self.call("x", "write", content="PRIVATE", file_path="x.css"))
        patch = "*** Begin Patch\n*** Update File: src/core.js\n+PRIVATE\n*** End Patch"
        row = self.call("x", "apply_patch", input=patch)
        self.assertIn("应用补丁 · core.js", row)
        self.assertNotIn("PRIVATE", row)
        self.assertIsNone(self.stream.feed('{"type":"tool_call","input":"PRIVATE'))
        self.assertIsNone(self.result("missing", "error"))
        self.assertIn("未知", self.result("x", "other"))
        self.assertIsNone(self.call("x", "bash\nPRIVATE"))



@unittest.skipIf(native.zstd is None, "optional stdlib zstd unavailable")
class LegacyDrawerTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.sid = "session-00000000-1111-2222-3333-444444444444"
        self.path = self.root / "project" / self.sid / "session.v4.jsonl.zstd"
        self.path.parent.mkdir(parents=True)
        self.meta = dict(run_id="first", cli="deepseek", cwd=str(self.root),
                         deepseek_session=dict(id=self.sid, turn=2),
                         started_at="2026-01-01T00:00:00Z", ended_at="2026-01-01T00:00:02Z")
        self.logs = dict(session_id="s",canvas_id="c",node_id="n",log="[DeepSeek] bash\n")
        self.start = 1767225600000
        self.events = [
            dict(type="session",version=4,id=self.sid,cwd=str(self.root)),
            dict(type="user/message",data="PRIVATE"),
            dict(type="tool/call",time=self.start,data=dict(turn=1)),
            dict(type="tool/call",time=self.start-1,data=dict(turn=2)),
            dict(type="tool/call",time=self.start,data=dict(turn=2,callId="a",name="bash",
                 arguments=json.dumps(dict(command="PRIVATE",description="检查语法")))),
            dict(type="tool/result",time=self.start+138,data=dict(turn=2,
                 message=dict(toolCallId="a",isError=True,content="PRIVATE"))),
        ]
        for stub in (patch.object(native.deepseek_sessions, "_root",return_value=self.root),
                     patch.object(native.history, "_resolve_node",return_value=("s", self.root))):
            stub.start()
            self.addCleanup(stub.stop)
        self.write()

    def write(self):
        (self.root/"meta.json").write_text(json.dumps(self.meta))
        with native.zstd.open(self.path,"wt") as stream:
            for event in self.events:
                stream.write(json.dumps(event)+"\n")

    def test_replay_uses_selected_turn_and_keeps_raw_log(self):
        rows = native.for_drawer(self.logs, "first")
        self.assertIn("#1 bash 失败 138ms · 检查语法",rows)
        self.assertNotIn("PRIVATE",rows)
        self.assertEqual(self.logs["log"],"[DeepSeek] bash\n")
        self.assertIsNone(native.for_drawer(self.logs,"other"))
        archive = self.root/"runs"/"first"
        archive.mkdir(parents=True)
        (self.root/"meta.json").rename(archive/"meta.json")
        (self.root/"meta.json").write_text('{"run_id":"second"}')
        self.assertEqual(native.for_drawer(self.logs,"first"), rows)

    def test_untrusted_or_partial_data_stays_counts_only(self):
        for changes in [dict(log_pruned=True), dict(log_truncated=True), dict(log="[DeepSeek] read"),
                        dict(log=self.logs["log"]*2)]:
            self.assertIsNone(native.for_drawer(dict(self.logs,**changes),"first"))
        self.events[0]["cwd"] = str(self.root/"different")
        self.write()
        self.assertIsNone(native.for_drawer(self.logs,"first"))
        self.path.write_bytes(b"broken")
        self.assertIsNone(native.for_drawer(self.logs,"first"))
