"""Compact receipt regression tests for core.brief.acceptance."""

import copy
import json
import unittest

from core import brief


PARENT_PLAN_SUMMARY = (
    "父节点计划长摘要：已梳理紧凑回执字段与验收口径。"
    + "以下细节仅供执行参考，成功父节点无需在紧凑回执中重复携带。" * 2
)
PARENT_VERIFY_SUMMARY = (
    "父节点复验长摘要：已完成独立复验与交付路径核对。"
    + "完整记录保留在历史运行中，成功父节点无需重复携带。" * 2
)
PARENT_PLAN_SELF_TEST_DETAIL = (
    "父节点计划自测明细：" + "覆盖字段统计、验收兼容与交付路径核对。" * 4
)
PARENT_PLAN_FILES = [
    f"docs/compact/parent_plan/delivery_note_for_successful_parent_{index:02d}.md"
    for index in range(1, 7)
]
PARENT_VERIFY_FILES = [
    f"docs/compact/parent_verify/verification_note_for_successful_parent_{index:02d}.md"
    for index in range(1, 7)
]

FINAL_SUMMARY = "已交付紧凑回执：保留成功末端摘要与交付路径"
FINAL_FILES = ["core/brief.py", "tests/test_compact_receipt.py"]
FINAL_SELF_TEST_DETAIL = "py_compile 与定向 unittest 通过"

FALLBACK_SUMMARY = "接手完成：保留交付摘要、路径、风险与转交原因"
FALLBACK_FILE = "docs/compact/handoff_note.md"
FALLBACK_REASON = "DeepSeek 首轮未生成交付文件，Kimi 独立接手完成"
FALLBACK_RISK = "需主控确认下游是否接受紧凑回执字段"

FAILED_REASON = "产物核验失败：缺少文件 out/report.json"
FAILED_MISSING = "out/report.json"
FAILED_CANDIDATE = "out/build/report.json"
FAILED_FALLBACK_REASON = "首轮产物缺失，接手重试后仍未生成报告"
FAILED_RISK = "下游报告缺失，需人工补齐后再验收"
FAILED_SELF_TEST_DETAIL = "自测失败：报告文件不存在"

REVIEW_REASON = "等待人工确认：回执字段需主控复核"
REVIEW_FILE = "docs/compact/review_note.md"
REVIEW_RISK = "人工确认后才能进入最终验收"


def _json_size(value):
    return len(json.dumps(value, ensure_ascii=False, default=str).encode("utf-8"))


def _add_raw_log_fields(meta, tag):
    meta.update(
        {
            "prompt": f"SECRET_PROMPT_{tag}",
            "command": f"SECRET_COMMAND_{tag}",
            "log": f"SECRET_LOG_{tag}",
            "log_tail": f"SECRET_LOG_TAIL_{tag}",
            "log_text": f"SECRET_LOG_TEXT_{tag}",
            "output": f"SECRET_OUTPUT_{tag}",
        }
    )
    return meta


class CompactReceiptTests(unittest.TestCase):
    REQUESTED = ["final_ok", "fallback_ok", "failed_missing", "review_gate"]

    def _selected(self):
        parent_plan = {
            "node_id": "parent_plan",
            "run_id": "run_parent_plan_001",
            "label": "梳理紧凑回执字段与验收摘要（父任务）",
            "cli": "deepseek",
            "status": "done",
            "verification": "passed",
            "attempt": 1,
            "exit_code": 0,
            "parent_ids": [],
            "artifacts": ["docs/compact/plan.md", "docs/compact/schema.md"],
            "artifact_check": {
                "checked": 2,
                "verified": 2,
                "missing": [],
                "unchanged": [],
            },
            "verify_cmd": "python3 -m unittest tests.test_compact_receipt",
            "verify_exit_code": 0,
            "handoff": {
                "schema_version": 1,
                "node_id": "parent_plan",
                "run_id": "run_parent_plan_001",
                "label": "梳理紧凑回执字段与验收摘要（父任务）",
                "summary": PARENT_PLAN_SUMMARY,
                "changed_files": list(PARENT_PLAN_FILES),
                "open_risks": [],
                "self_test": {
                    "status": "passed",
                    "detail": PARENT_PLAN_SELF_TEST_DETAIL,
                },
                "status": "done",
                "verification": "passed",
                "exit_code": 0,
                "verify_exit_code": 0,
            },
        }
        _add_raw_log_fields(parent_plan, "PARENT_PLAN")

        parent_verify = {
            "node_id": "parent_verify",
            "run_id": "run_parent_verify_002",
            "label": "独立复验父任务交付路径",
            "cli": "codex",
            "status": "done",
            "verification": "passed",
            "attempt": 1,
            "exit_code": 0,
            "parent_ids": [],
            "artifacts": ["docs/compact/verification.md"],
            "artifact_check": {
                "checked": 1,
                "verified": 1,
                "missing": [],
                "unchanged": [],
            },
            "verify_cmd": "python3 -m py_compile tests/test_compact_receipt.py",
            "verify_exit_code": 0,
            "handoff": {
                "schema_version": 1,
                "node_id": "parent_verify",
                "run_id": "run_parent_verify_002",
                "label": "独立复验父任务交付路径",
                "summary": PARENT_VERIFY_SUMMARY,
                "changed_files": list(PARENT_VERIFY_FILES),
                "open_risks": [],
                "status": "done",
                "verification": "passed",
                "exit_code": 0,
                "verify_exit_code": 0,
            },
        }
        _add_raw_log_fields(parent_verify, "PARENT_VERIFY")

        final_ok = {
            "node_id": "final_ok",
            "run_id": "run_final_ok_003",
            "label": "输出紧凑回执与验证结果",
            "cli": "deepseek",
            "status": "done",
            "verification": "passed",
            "attempt": 1,
            "exit_code": 0,
            "parent_ids": ["parent_plan", "parent_verify"],
            "artifacts": list(FINAL_FILES),
            "artifact_check": {
                "checked": 2,
                "verified": 2,
                "missing": [],
                "unchanged": [],
            },
            "verify_cmd": "python3 -m py_compile tests/test_compact_receipt.py",
            "verify_exit_code": 0,
            "handoff": {
                "schema_version": 1,
                "node_id": "final_ok",
                "run_id": "run_final_ok_003",
                "label": "输出紧凑回执与验证结果",
                "summary": FINAL_SUMMARY,
                "changed_files": list(FINAL_FILES),
                "open_risks": [],
                "self_test": {
                    "status": "passed",
                    "detail": FINAL_SELF_TEST_DETAIL,
                },
                "status": "done",
                "verification": "passed",
                "exit_code": 0,
                "verify_exit_code": 0,
            },
        }
        _add_raw_log_fields(final_ok, "FINAL_OK")

        fallback_ok = {
            "node_id": "fallback_ok",
            "run_id": "run_fallback_ok_004",
            "label": "接手完成回执风险说明",
            "cli": "kimi",
            "status": "done",
            "verification": "rechecked",
            "attempt": 2,
            "exit_code": 0,
            "parent_ids": ["parent_verify"],
            "artifacts": [FALLBACK_FILE],
            "artifact_check": {
                "checked": 1,
                "verified": 1,
                "missing": [],
                "unchanged": [],
            },
            "fallback_from": "deepseek",
            "fallback_reason": FALLBACK_REASON,
            "handoff": {
                "schema_version": 1,
                "node_id": "fallback_ok",
                "run_id": "run_fallback_ok_004",
                "label": "接手完成回执风险说明",
                "summary": FALLBACK_SUMMARY,
                "changed_files": [FALLBACK_FILE],
                "open_risks": [FALLBACK_RISK],
                "self_test": {
                    "status": "passed",
                    "detail": "独立复验通过，风险已记录",
                },
                "status": "done",
                "verification": "rechecked",
                "exit_code": 0,
            },
        }
        _add_raw_log_fields(fallback_ok, "FALLBACK_OK")

        failed_missing = {
            "node_id": "failed_missing",
            "run_id": "run_failed_missing_005",
            "label": "生成下游报告",
            "cli": "kimi",
            "status": "failed",
            "verification": "failed",
            "attempt": 2,
            "exit_code": 1,
            "reason": FAILED_REASON,
            "parent_ids": ["parent_plan"],
            "artifacts": [FAILED_MISSING],
            "artifact_check": {
                "checked": 1,
                "verified": 0,
                "missing": [FAILED_MISSING],
                "unchanged": [],
                "candidates": {FAILED_MISSING: [FAILED_CANDIDATE]},
            },
            "verify_cmd": f"test -f {FAILED_MISSING}",
            "verify_exit_code": 1,
            "fallback_from": "deepseek",
            "fallback_reason": FAILED_FALLBACK_REASON,
            "handoff": {
                "schema_version": 1,
                "node_id": "failed_missing",
                "run_id": "run_failed_missing_005",
                "label": "生成下游报告",
                "summary": "报告未生成，保留失败原因与风险",
                "changed_files": [],
                "open_risks": [FAILED_RISK],
                "self_test": {
                    "status": "failed",
                    "detail": FAILED_SELF_TEST_DETAIL,
                },
                "status": "failed",
                "verification": "failed",
                "exit_code": 1,
                "verify_exit_code": 1,
            },
        }
        _add_raw_log_fields(failed_missing, "FAILED_MISSING")

        review_gate = {
            "node_id": "review_gate",
            "run_id": "run_review_gate_006",
            "label": "等待人工确认回执字段",
            "cli": "codex",
            "status": "review",
            "verification": "artifacts_checked",
            "attempt": 1,
            "exit_code": 0,
            "reason": REVIEW_REASON,
            "parent_ids": ["parent_verify"],
            "artifacts": [REVIEW_FILE],
            "artifact_check": {
                "checked": 1,
                "verified": 1,
                "missing": [],
                "unchanged": [],
            },
            "handoff": {
                "schema_version": 1,
                "node_id": "review_gate",
                "run_id": "run_review_gate_006",
                "label": "等待人工确认回执字段",
                "summary": "等待人工确认的交付说明",
                "changed_files": [REVIEW_FILE],
                "open_risks": [REVIEW_RISK],
                "status": "review",
                "verification": "artifacts_checked",
                "exit_code": 0,
            },
        }
        _add_raw_log_fields(review_gate, "REVIEW_GATE")

        return [
            parent_plan,
            parent_verify,
            final_ok,
            fallback_ok,
            failed_missing,
            review_gate,
        ]

    def _expected_acceptance(self, next_step):
        return {
            "requested": 4,
            "status": {"done": 4, "failed": 1, "review": 1},
            "self_test": {"passed": 3, "failed": 1},
            "verification": {
                "passed": 3,
                "rechecked": 1,
                "failed": 1,
                "artifacts_checked": 1,
            },
            "artifacts": {"declared": 8, "checked": 8, "verified": 7},
            "commands": {"passed": 3, "failed": 1},
            "focus": [
                {"node_id": "fallback_ok", "reasons": ["open_risks"]},
                {
                    "node_id": "failed_missing",
                    "reasons": ["failed", "self_test_failed", "open_risks"],
                },
                {"node_id": "review_gate", "reasons": ["review", "open_risks"]},
            ],
            "next": next_step,
        }

    def _assert_node_identity(self, receipt, selected):
        self.assertEqual(len(receipt["nodes"]), len(selected))
        expected_ids = {meta["node_id"] for meta in selected}
        actual_ids = {item["node_id"] for item in receipt["nodes"]}
        self.assertEqual(actual_ids, expected_ids)
        statuses = {meta["node_id"]: meta["status"] for meta in selected}
        for item in receipt["nodes"]:
            self.assertIn("node_id", item)
            self.assertIn("status", item)
            self.assertEqual(item["status"], statuses[item["node_id"]])

    @staticmethod
    def _dump(value):
        return json.dumps(value, ensure_ascii=False, default=str)

    def test_unknown_receipt_rejected(self):
        with self.assertRaises(ValueError):
            brief.acceptance([], [], "completed", receipt="silent")

    def test_default_and_compact_match_full_acceptance_statistics(self):
        events = (
            ("completed", "final_review"),
            ("attention", "resolve_issues"),
            ("timeout", "resume_wait"),
        )
        for event, next_step in events:
            with self.subTest(event=event):
                selected = self._selected()
                full = brief.acceptance(
                    copy.deepcopy(selected),
                    list(self.REQUESTED),
                    event,
                    receipt="full",
                )
                compact = brief.acceptance(
                    copy.deepcopy(selected),
                    list(self.REQUESTED),
                    event,
                    receipt="compact",
                )
                default = brief.acceptance(
                    copy.deepcopy(selected), list(self.REQUESTED), event
                )
                expected = self._expected_acceptance(next_step)

                self.assertEqual(full["acceptance"], expected)
                self.assertEqual(compact["acceptance"], expected)
                self.assertEqual(default["acceptance"], expected)
                self.assertEqual(default, compact)
                self._assert_node_identity(full, selected)
                self._assert_node_identity(compact, selected)

    def test_full_receipt_preserves_010_node_details(self):
        selected = self._selected()
        full = brief.acceptance(
            copy.deepcopy(selected),
            list(self.REQUESTED),
            "attention",
            receipt="full",
        )
        by_id = {item["node_id"]: item for item in full["nodes"]}

        self.assertEqual(by_id["parent_plan"]["summary"], PARENT_PLAN_SUMMARY)
        self.assertEqual(by_id["parent_plan"]["changed_files"], PARENT_PLAN_FILES)
        self.assertEqual(
            by_id["parent_plan"]["self_test"],
            {"status": "passed", "detail": PARENT_PLAN_SELF_TEST_DETAIL},
        )
        self.assertEqual(by_id["parent_verify"]["summary"], PARENT_VERIFY_SUMMARY)
        self.assertEqual(
            by_id["parent_verify"]["changed_files"], PARENT_VERIFY_FILES
        )

        final_ok = by_id["final_ok"]
        self.assertEqual(final_ok["summary"], FINAL_SUMMARY)
        self.assertEqual(final_ok["changed_files"], FINAL_FILES)
        self.assertEqual(
            final_ok["self_test"],
            {"status": "passed", "detail": FINAL_SELF_TEST_DETAIL},
        )
        self.assertEqual(final_ok["verify_exit_code"], 0)

        fallback = by_id["fallback_ok"]
        self.assertEqual(fallback["fallback_from"], "deepseek")
        self.assertEqual(fallback["fallback_reason"], FALLBACK_REASON)
        self.assertEqual(fallback["open_risks"], [FALLBACK_RISK])
        self.assertEqual(fallback["summary"], FALLBACK_SUMMARY)
        self.assertEqual(fallback["changed_files"], [FALLBACK_FILE])

        failed = by_id["failed_missing"]
        self.assertEqual(failed["reason"], FAILED_REASON)
        self.assertEqual(failed["missing"], [FAILED_MISSING])
        self.assertEqual(
            failed["candidates"], {FAILED_MISSING: [FAILED_CANDIDATE]}
        )
        self.assertEqual(failed["fallback_from"], "deepseek")
        self.assertEqual(failed["fallback_reason"], FAILED_FALLBACK_REASON)
        self.assertEqual(failed["open_risks"], [FAILED_RISK])
        self.assertEqual(
            failed["self_test"],
            {"status": "failed", "detail": FAILED_SELF_TEST_DETAIL},
        )
        self.assertEqual(failed["verify_exit_code"], 1)

        review = by_id["review_gate"]
        self.assertEqual(review["reason"], REVIEW_REASON)
        self.assertEqual(review["open_risks"], [REVIEW_RISK])
        self.assertNotIn("SECRET_", self._dump(full))

    def test_compact_keeps_successful_terminal_delivery_and_exceptions(self):
        selected = self._selected()
        compact = brief.acceptance(
            copy.deepcopy(selected),
            list(self.REQUESTED),
            "attention",
            receipt="compact",
        )
        self._assert_node_identity(compact, selected)
        by_id = {item["node_id"]: item for item in compact["nodes"]}

        final_text = self._dump(by_id["final_ok"])
        self.assertIn(FINAL_SUMMARY, final_text)
        for path in FINAL_FILES:
            self.assertIn(path, final_text)

        fallback_text = self._dump(by_id["fallback_ok"])
        self.assertIn(FALLBACK_SUMMARY, fallback_text)
        self.assertIn(FALLBACK_FILE, fallback_text)
        self.assertIn(FALLBACK_REASON, fallback_text)
        self.assertIn(FALLBACK_RISK, fallback_text)

        failed_text = self._dump(by_id["failed_missing"])
        for expected in (
            FAILED_REASON,
            FAILED_MISSING,
            FAILED_FALLBACK_REASON,
            FAILED_RISK,
            FAILED_SELF_TEST_DETAIL,
        ):
            self.assertIn(expected, failed_text)
        self.assertEqual(by_id["failed_missing"]["status"], "failed")

        review_text = self._dump(by_id["review_gate"])
        self.assertIn(REVIEW_REASON, review_text)
        self.assertIn(REVIEW_RISK, review_text)
        self.assertEqual(by_id["review_gate"]["status"], "review")

        focus_ids = {
            item["node_id"] for item in compact["acceptance"]["focus"]
        }
        self.assertEqual(
            focus_ids, {"fallback_ok", "failed_missing", "review_gate"}
        )
        self.assertTrue(focus_ids.issubset(by_id))

    def test_compact_drops_long_fields_from_successful_parents(self):
        selected = self._selected()
        full = brief.acceptance(
            copy.deepcopy(selected),
            list(self.REQUESTED),
            "attention",
            receipt="full",
        )
        compact = brief.acceptance(
            copy.deepcopy(selected),
            list(self.REQUESTED),
            "attention",
            receipt="compact",
        )
        full_by_id = {item["node_id"]: item for item in full["nodes"]}
        compact_by_id = {item["node_id"]: item for item in compact["nodes"]}

        parent_cases = (
            (
                "parent_plan",
                PARENT_PLAN_SUMMARY,
                PARENT_PLAN_FILES,
                PARENT_PLAN_SELF_TEST_DETAIL,
            ),
            (
                "parent_verify",
                PARENT_VERIFY_SUMMARY,
                PARENT_VERIFY_FILES,
                None,
            ),
        )
        for parent_id, summary, files, detail in parent_cases:
            with self.subTest(parent=parent_id):
                full_text = self._dump(full_by_id[parent_id])
                self.assertIn(summary, full_text)
                for path in files:
                    self.assertIn(path, full_text)
                if detail is not None:
                    self.assertIn(detail, full_text)

                compact_text = self._dump(compact_by_id[parent_id])
                self.assertNotIn(summary, compact_text)
                self.assertEqual(compact_by_id[parent_id]["changed_files"], files[:3])
                self.assertTrue(compact_by_id[parent_id]["truncated"])
                if detail is not None:
                    self.assertNotIn(detail, compact_text)

    def test_six_node_compact_payload_is_reduced_and_has_no_logs(self):
        selected = self._selected()
        self.assertEqual(len(selected), 6)
        self.assertEqual(len(self.REQUESTED), 4)
        self.assertIn("SECRET_LOG_PARENT_PLAN", self._dump(selected))

        full = brief.acceptance(
            copy.deepcopy(selected),
            list(self.REQUESTED),
            "attention",
            receipt="full",
        )
        compact = brief.acceptance(
            copy.deepcopy(selected),
            list(self.REQUESTED),
            "attention",
            receipt="compact",
        )
        self.assertEqual(len(full["nodes"]), 6)
        self.assertEqual(len(compact["nodes"]), 6)

        full_nodes_size = _json_size(full["nodes"])
        compact_nodes_size = _json_size(compact["nodes"])
        self.assertLess(
            compact_nodes_size,
            full_nodes_size,
            msg=(
                f"compact nodes increased: {compact_nodes_size} bytes "
                f"vs full {full_nodes_size} bytes"
            ),
        )
        self.assertLess(
            compact_nodes_size,
            full_nodes_size * 0.7,
            msg=(
                "compact nodes must materially reduce a realistic six-node "
                f"payload: {compact_nodes_size} bytes vs full "
                f"{full_nodes_size} bytes"
            ),
        )
        self.assertLess(_json_size(compact), _json_size(full))

        serialized = self._dump(compact)
        self.assertNotIn("SECRET_", serialized)
        self.assertNotIn("SECRET_", self._dump(compact["acceptance"]))
        for item in compact["nodes"]:
            for forbidden_key in ("log", "log_tail", "log_text", "output"):
                self.assertNotIn(forbidden_key, item)


if __name__ == "__main__":
    unittest.main()
