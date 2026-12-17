import copy
import json
import unittest

from core.packet import build


def _size(value):
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


class PacketTests(unittest.TestCase):
    def test_long_chinese_content_is_bounded_and_truncated(self):
        inputs = [
            {
                "node_id": f"node-{index}",
                "run_id": f"run-{index}",
                "summary": "中文长内容" * 400,
            }
            for index in range(64)
        ]

        result = build(inputs)

        self.assertLessEqual(_size(result), 4096)
        self.assertTrue(all(item["truncated"] for item in result))

    def test_excessive_data_degrades_without_losing_ids(self):
        inputs = [
            {
                "node_id": f"node-{index}",
                "run_id": f"run-{index}",
                "summary": "数据" * 200,
                "changed_files": [f"src/模块_{index}_{item}.py" for item in range(20)],
                "open_risks": ["风险" * 50],
            }
            for index in range(64)
        ]

        result = build(inputs)

        self.assertEqual(
            [(item["node_id"], item["run_id"]) for item in result],
            [(f"node-{index}", f"run-{index}") for index in range(64)],
        )

    def test_input_is_unchanged_and_execution_fields_are_omitted(self):
        inputs = [
            {
                "node_id": "node-1",
                "run_id": "run-1",
                "summary": "完成",
                "changed_files": ["模块.py"],
                "prompt": "合成提示",
                "command": "echo synthetic",
                "log": "合成日志",
            }
        ]
        original = copy.deepcopy(inputs)

        result = build(inputs)

        self.assertEqual(inputs, original)
        self.assertTrue({"prompt", "command", "log"}.isdisjoint(result[0]))


if __name__ == "__main__":
    unittest.main()
