"""Typed deliveries. Worker statements never replace independently captured evidence."""
from __future__ import annotations

TYPES = ("discussion", "code", "document", "bugfix", "prototype")
RISKS = ("low", "medium", "high")
REVIEW = {
    "discussion": "比较各方依据、取舍、分歧和风险，核实关键事实",
    "code": "审查关键差异，独立验证核心流程及跨模块集成",
    "document": "对照修改位置与前后差异，核验业务逻辑和一致性",
    "bugfix": "复现原问题，核验修复并回归受影响路径",
    "prototype": "实际打开页面，操作关键交互并检查视觉效果",
}
FIELDS = {
    "code": {"implementation": "实现与影响范围", "tests": "测试范围与结果"},
    "document": {"locations": "章节或段落", "edits": "调整前后及原因"},
    "bugfix": {"cause": "根因", "fix": "修复内容", "regression": "复现与回归结果"},
    "prototype": {"pages": "页面变更", "interactions": "交互清单", "tests": "操作检查结果"},
}
ANSWER_LIMIT = 65536


def validate(spec):
    kind = spec.get("task_type")
    risk = spec.get("risk_level")
    if kind is None and risk is None:
        return  # Preserve the 0.12 contract, including task fingerprints.
    if kind not in TYPES:
        raise ValueError("task_type 需要指定 " + "/".join(TYPES))
    if risk is not None and risk not in RISKS:
        raise ValueError("risk_level 需要指定 low/medium/high")
    spec["risk_level"] = risk or "medium"
    if kind == "discussion" and (spec["cli"] == "shell" or spec["artifacts"]
            or spec.get("verify_cmd") or spec.get("workspace_mode") != "shared"):
        raise ValueError("discussion 仅用于只读模型讨论，不接受文件、验收命令或隔离写入")


def prompt_for(kind):
    if kind == "discussion":
        return ("\n只读方案讨论。不得修改文件或调用其他代理。只在最终回答给出完整方案，"
                "先简述建议，再列出关键依据、备选方案的取舍、争议和风险。无需代码自测或写报告文件。"
                "以 CLI_MESH_ANSWER_BEGIN 单独一行开始，CLI_MESH_ANSWER_END 单独一行结束。")
    return ("\n请在交付 JSON 增加 details 对象，实际未验证的项如实说明。字符串字段为 "
            + "、".join(f"{key}（{value}）" for key, value in FIELDS[kind].items()))


class Answer:
    """Fallback for text-only CLIs. Never treat a raw transcript as an answer."""
    def __init__(self):
        self.parts = None
        self.size = 0
        self.text = ""

    def feed(self, line):
        for value in line.splitlines():
            if value.strip() == "CLI_MESH_ANSWER_BEGIN":
                self.parts, self.size, self.text = [], 0, ""
            elif self.parts is not None:
                if value.strip() == "CLI_MESH_ANSWER_END":
                    self.text = "\n".join(self.parts).strip()
                    self.parts = None
                elif self.size <= ANSWER_LIMIT:
                    self.parts.append(value[:ANSWER_LIMIT + 1])
                    self.size += len(value) + 1


def final_text(text):
    text = text.strip()
    return text.removeprefix("CLI_MESH_ANSWER_BEGIN").removesuffix("CLI_MESH_ANSWER_END").strip()


def build(meta, result, report, evidence, answer):
    kind, risk = meta["task_type"], meta["risk_level"]
    scope = {"low": "抽检关键路径", "medium": "复核关键差异与业务流程",
             "high": "完整审查相关内容，独立验证边界、权限与异常路径"}
    delivery = dict(task_type=kind, risk_level=risk, review=scope[risk] + "。" + REVIEW[kind])
    if kind == "discussion":
        delivery.update(answer=answer[:ANSWER_LIMIT], truncated=len(answer) > ANSWER_LIMIT)
        return delivery
    data = (report[0] or {}) if report else {}
    details = data.get("details")
    if isinstance(details, dict):
        delivery["reported"] = {k: v.strip()[:500] for k in FIELDS[kind]
                                if isinstance((v := details.get(k)), str) and v.strip()}
    if evidence is not None:
        delivery["evidence"] = evidence
    if meta.get("verify_cmd"):
        delivery["verify_exit_code"] = result.get("verify_exit_code")
    return delivery


def issues(meta):
    delivery = meta.get("delivery") or {}
    kind = meta.get("task_type")
    if not kind or meta.get("status") not in ("done", "review"):
        return []
    reasons = []
    if meta.get("risk_level") == "high":
        reasons.append("high_risk")
    if kind == "discussion":
        if not delivery.get("answer"):
            reasons.append("missing_answer")
        if delivery.get("truncated"):
            reasons.append("answer_truncated")
    else:
        evidence = delivery.get("evidence") or {}
        if not evidence.get("files") and meta.get("workspace_mode") != "integration":
            reasons.append("missing_diff")
        if evidence.get("truncated") or any(
                f.get("status") in ("missing", "rejected", "unreadable", "unchanged")
                for f in evidence.get("files", ())):
            reasons.append("incomplete_diff")
        if meta.get("cli") != "shell" and not FIELDS[kind].keys() <= (delivery.get("reported") or {}).keys():
            reasons.append("incomplete_report")
        if meta.get("allow_overlap"):
            reasons.append("check_overlapping_writes")
        if meta.get("fallback_from") or meta.get("attempt", 1) > 1:
            reasons.append("check_prior_attempts")
    return reasons
