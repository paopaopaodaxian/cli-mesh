import json
import unittest

from core import handoff


def _json_size(value):
    return len(json.dumps(value, ensure_ascii=False, default=str).encode("utf-8"))


class CompactLimitsTest(unittest.TestCase):
    def test_long_chinese_content_stays_within_limit_and_preserves_ids(self):
        parents = [
            {
                "handoff": {
                    "schema_version": 1,
                    "node_id": f"node-{index}",
                    "run_id": f"run-{index}",
                    "label": "中文节点",
                    "summary": "中文长内容" * 200,
                    "changed_files": [f"src/模块_{index}.py"],
                    "status": "done",
                }
            }
            for index in range(64)
        ]

        compacted = handoff.compact(parents)

        self.assertLessEqual(_json_size(compacted), 24 * 1024)
        self.assertEqual(
            [(item["node_id"], item["run_id"]) for item in compacted],
            [(f"node-{index}", f"run-{index}") for index in range(64)],
        )

    def test_excessive_identifiers_raise_clear_value_error(self):
        parents = [
            {
                "node_id": f"node-{index}-" + "n" * 256,
                "run_id": f"run-{index}-" + "r" * 256,
            }
            for index in range(128)
        ]

        with self.assertRaises(ValueError) as context:
            handoff.compact(parents)

        self.assertEqual(
            str(context.exception),
            "上游标识总计超过 24 KB，请分组提交",
        )


if __name__ == "__main__":
    unittest.main()
