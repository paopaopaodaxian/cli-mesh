"""Delta receipt tests for core.brief.acceptance."""
import copy
import json
import unittest
from core import brief
RAW = ("prompt", "command", "log", "log_tail", "log_text", "output")
REQUESTED = ["upstream", "legacy", "untested", "failed", "review"]
FILES = ["core/a.py", "tests/test_delta.py"]
CHANGES, REQS = "新增 delta 回执字段与回归测试", ["REQ-1", "REQ-2"]
RISK = "需主控确认下游接受 delta 回执"
FAIL_REASON = "产物核验失败：缺少 out/report.json"
FALLBACK = "首轮未完成，转交后仍未通过"
TEST_DETAIL = "自测失败：报告文件不存在"
REVIEW, REVIEW_RISK = "等待人工确认回执字段", "人工确认后才能进入最终验收"
def _node(nid, cli, status, verification, **extra):
    handoff = {"summary": f"交付 {nid}", "status": status, "verification": verification}
    handoff.update(extra.pop("handoff", {}))
    meta = {"node_id": nid, "run_id": f"run_{nid}", "cli": cli, "status": status,
            "verification": verification, "attempt": 1, "parent_ids": [],
            "artifacts": [f"docs/{nid}.md"],
            "artifact_check": {"checked": 1, "missing": [],
                               "verified": 0 if verification in ("failed", "not_run") else 1},
            "handoff": handoff}
    meta.update(extra)
    meta.update({key: f"SECRET_{nid}_{key}" for key in RAW})
    return meta
def _selected():
    return [
        _node("upstream", "deepseek", "done", "passed", handoff={
            "changed_files": list(FILES), "changes": CHANGES,
            "requirement_ids": list(REQS),
            "self_test": {"status": "passed", "detail": "py_compile 通过"}}),
        _node("legacy", "codex", "done", "passed", parent_ids=["upstream"],
              handoff={"changed_files": ["docs/old.md"]}),
        _node("untested", "deepseek", "done", "not_run", parent_ids=["upstream"],
              handoff={"changed_files": ["docs/pending.md"]}),
        _node("failed", "kimi", "failed", "failed", parent_ids=["upstream"],
              reason=FAIL_REASON, fallback_from="deepseek", fallback_reason=FALLBACK,
              handoff={"open_risks": [RISK],
                       "self_test": {"status": "failed", "detail": TEST_DETAIL}}),
        _node("review", "codex", "review", "artifacts_checked", parent_ids=["legacy"],
              reason=REVIEW, handoff={"open_risks": [REVIEW_RISK]}),
    ]
class DeltaReceiptTests(unittest.TestCase):
    def _receipt(self, selected, event, receipt):
        return brief.acceptance(selected, list(REQUESTED), event, receipt=receipt)
    def test_acceptance_matches_compact_and_full(self):
        for event, next_step in (("completed", "final_review"),
                                 ("attention", "resolve_issues"),
                                 ("timeout", "resume_wait")):
            with self.subTest(event=event):
                selected = _selected()
                full = self._receipt(copy.deepcopy(selected), event, "full")
                compact = self._receipt(copy.deepcopy(selected), event, "compact")
                delta = self._receipt(selected, event, "delta")
                self.assertEqual(delta["acceptance"], full["acceptance"])
                self.assertEqual(delta["acceptance"], compact["acceptance"])
                self.assertEqual(delta["acceptance"]["requested"], len(REQUESTED))
                self.assertEqual(delta["acceptance"]["next"], next_step)
                self.assertEqual({n["node_id"] for n in delta["nodes"]}, set(REQUESTED))
    def test_delta_fields_legacy_exceptions_and_immutability(self):
        selected = _selected()
        snapshot = copy.deepcopy(selected)
        requested = list(REQUESTED)
        delta = brief.acceptance(selected, requested, "attention", receipt="delta")
        self.assertEqual(selected, snapshot)
        self.assertEqual(requested, REQUESTED)
        by_id = {n["node_id"]: n for n in delta["nodes"]}
        up = by_id["upstream"]
        self.assertEqual(up["changed_files"], FILES)
        self.assertIsInstance(up["changes"], str)
        self.assertEqual(up["changes"], CHANGES)
        self.assertIsInstance(up["requirement_ids"], list)
        self.assertTrue(all(isinstance(v, str) for v in up["requirement_ids"]))
        self.assertEqual(up["requirement_ids"], REQS)
        self.assertEqual(up["verification"], "passed")
        legacy = by_id["legacy"]
        self.assertEqual((legacy["changed_files"], legacy["verification"]),
                         (["docs/old.md"], "passed"))
        pending = by_id["untested"]
        self.assertEqual(pending["verification"], "not_run")
        self.assertEqual(pending.get("self_test", {}).get("status"), "missing")
        failed = by_id["failed"]
        self.assertEqual(failed["status"], "failed")
        self.assertEqual(failed["reason"], FAIL_REASON)
        self.assertEqual(failed["open_risks"], [RISK])
        self.assertEqual(failed["self_test"], {"status": "failed", "detail": TEST_DETAIL})
        self.assertEqual((failed["fallback_from"], failed["fallback_reason"]),
                         ("deepseek", FALLBACK))
        review = by_id["review"]
        self.assertEqual(review["status"], "review")
        self.assertEqual(review["reason"], REVIEW)
        self.assertEqual(review["open_risks"], [REVIEW_RISK])
        self.assertNotIn("SECRET_", json.dumps(delta, ensure_ascii=False, default=str))
        for node in delta["nodes"]:
            for key in RAW:
                self.assertNotIn(key, node)
if __name__ == "__main__":
    unittest.main()
