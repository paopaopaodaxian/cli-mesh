import copy
import unittest

from core.digest import build


class DigestTest(unittest.TestCase):
    def test_empty_and_legacy_node(self):
        empty = build({})
        for section in ("目标", "执行完成", "关键决策", "涉及文件", "风险和待处理", "下一步"):
            self.assertIn(f"## {section}", empty)
        detail = {"session": {"title": "旧会话"}, "canvases": [{
            "name": "旧画布", "nodes": [{
                "label": "旧任务\n已完成", "status": "done",
                "changed_files": ["src/old.py"], "open_risks": ["待核实"],
                "decision": {"action": "approve"},
            }],
        }]}
        result = build(detail)
        self.assertIn("旧任务 已完成", result)
        self.assertIn("src/old.py", result)
        self.assertIn("待补充明确决策及原因", result)

    def test_recent_activity_and_recheck(self):
        detail = {"session": {"title": "项目\n交接"}, "canvases": [
            {"name": "旧画布", "updated_at": "2026-01-01T00:00:00Z", "nodes": [{
                "label": "旧任务", "status": "done", "ended_at": "2026-01-01T00:00:00Z",
            }]},
            {"name": "新画布", "updated_at": "2026-02-01T00:00:00Z", "nodes": [{
                "label": "新任务", "status": "done", "ended_at": "2026-02-01T00:00:00Z",
                "verification": "rechecked",
                "handoff": {"summary": "完成修复\n等待交接", "verification": "rechecked"},
            }]},
        ]}
        result = build(detail)
        self.assertIn("会话：项目 交接", result)
        self.assertIn("最近画布：新画布", result)
        self.assertIn("【已复验】完成修复 等待交接", result)
        self.assertLess(result.index("完成修复"), result.index("旧画布 / 旧任务"))

    def test_decisions_files_and_pending_states(self):
        nodes = [
            {"label": "构建", "status": "failed", "reason": "核验失败\n待排查",
             "decision": {"action": "approve", "reason": "保留兼容"},
             "handoff": {"changed_files": ["src/a.py", "src/a.py", "/tmp/a.py",
                                            "../a.py", r"C:\tmp\a.py"],
                         "open_risks": ["风险\n未解除"]}},
            {"label": "发布", "status": "review"},
            {"label": "索引", "status": "running"},
        ]
        result = build({"canvases": [{"name": "工作", "nodes": nodes}]})
        self.assertIn("approve，保留兼容", result)
        self.assertEqual(result.count("src/a.py"), 1)
        self.assertNotIn("/tmp/a.py", result)
        self.assertNotIn(r"C:\tmp\a.py", result)
        for text in ("失败，核验失败 待排查", "待人工确认", "运行中", "风险 未解除"):
            self.assertIn(text, result)
        self.assertIn("排查失败或阻塞原因", result)

    def test_sensitive_fields_are_ignored_and_input_is_unchanged(self):
        detail = {"session": {"title": "安全", "session_id": "secret-session"},
                  "canvases": [{"name": "画布", "canvas_id": "secret-canvas", "nodes": [{
                      "node_id": "secret-node", "run_id": "secret-run", "label": "任务",
                      "status": "done", "prompt": "SECRET_PROMPT", "command": "SECRET_COMMAND",
                      "log_tail": "SECRET_LOG", "handoff": {"summary": "结果 /Users/me/a.txt\n已记录"},
                  }]}]}
        original = copy.deepcopy(detail)
        result = build(detail)
        self.assertEqual(detail, original)
        for secret in ("secret-session", "secret-canvas", "secret-node", "secret-run",
                       "SECRET_PROMPT", "SECRET_COMMAND", "SECRET_LOG", "/Users/me/a.txt"):
            self.assertNotIn(secret, result)
        self.assertIn("[路径已省略] 已记录", result)

    def test_prioritize_deliverables_and_skip_shell_output(self):
        nodes = [dict(cli="shell", label=f"检查 {i}", status="done",
                      handoff={"summary": "SECRET_OUTPUT"}) for i in range(10)]
        nodes.append(dict(cli="kimi", status="done", label="发布报告", verification="passed"))
        result = build({"canvases": [dict(nodes=nodes)]})
        self.assertIn("【验收通过】发布报告", result)
        self.assertNotIn("SECRET_OUTPUT", result)

    def test_long_input_is_bounded_with_cut_markers(self):
        nodes = [{
            "label": f"任务{index}", "status": "done",
            "ended_at": f"2026-01-01T00:00:{index:02d}Z",
            "decision": {"action": "approve", "reason": "原因" + "长" * 300},
            "handoff": {"summary": "摘要" + "长" * 400,
                        "changed_files": [f"src/{index}.py"],
                        "open_risks": ["风险" + "长" * 300]},
        } for index in range(20)]
        result = build({"session": {"title": "题" * 500},
                        "canvases": [{"name": "画布", "nodes": nodes}]})
        self.assertLessEqual(len(result), 3200)
        self.assertGreaterEqual(result.count("[本区已截断]"), 4)
        self.assertIn("[条目已截断]", result)


if __name__ == "__main__":
    unittest.main()
