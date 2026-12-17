"""Build a compact Markdown handoff from stored session details."""

import posixpath
import re
from pathlib import PureWindowsPath

from . import issues

_ABSOLUTE = re.compile(r"(?<![\w.])(?:[A-Za-z]:[\\/][^\s]*|/[^\s]+|\\[^\s]+)")
_SECTION_CUT = "- …[本区已截断]\n"
_ITEM_CUT = "…[条目已截断]"


def _clean(value):
    if not isinstance(value, str):
        return ""
    return _ABSOLUTE.sub("[路径已省略]", " ".join(value.split())).strip()


def _file(value):
    if not isinstance(value, str):
        return ""
    raw = " ".join(value.split())
    win = PureWindowsPath(raw)
    if not raw or raw.startswith("~") or win.drive or win.is_absolute():
        return ""
    path = posixpath.normpath(raw.replace("\\", "/"))
    if path.startswith(("/", "../")) or path in (".", ".."):
        return ""
    return path


def _time(value):
    keys = ("ended_at", "updated_at", "created_at", "started_at")
    return max((value.get(key, "") for key in keys
                if isinstance(value.get(key), str)), default="")


def _field(node, key):
    sources = (node.get("handoff"), node, node.get("result"))
    for source in sources:
        if isinstance(source, dict) and source.get(key) is not None:
            return source[key]
    return None


def _section(title, items, budget, max_items):
    out = f"## {title}\n"
    used = 0
    truncated = False
    for item in items:
        text = _clean(item)
        if not text:
            continue
        if len(text) > 240:
            text = text[:240 - len(_ITEM_CUT)] + _ITEM_CUT
            truncated = True
        line = f"- {text}\n"
        if used >= max_items or len(out) + len(line) + len(_SECTION_CUT) > budget:
            truncated = True
            break
        out += line
        used += 1
    if not used:
        out += "- 暂无记录。\n"
    if truncated:
        out += _SECTION_CUT
    return out


def build(detail) -> str:
    if not isinstance(detail, dict):
        detail = {}
    session = detail.get("session")
    session = session if isinstance(session, dict) else {}
    raw_canvases = detail.get("canvases")
    raw_canvases = raw_canvases if isinstance(raw_canvases, list) else []
    groups = []
    for canvas in raw_canvases:
        if not isinstance(canvas, dict):
            continue
        raw_nodes = canvas.get("nodes")
        raw_nodes = raw_nodes if isinstance(raw_nodes, list) else []
        nodes = [node for node in raw_nodes if isinstance(node, dict)]
        groups.append((canvas, nodes))
    groups.sort(key=lambda item: max(
        [_time(item[0])] + [_time(node) for node in item[1]]), reverse=True)
    entries = [(canvas, node) for canvas, nodes in groups for node in nodes]
    entries.sort(key=lambda item: _time(item[1]), reverse=True)

    latest = _clean(groups[0][0].get("name")) if groups else ""
    goal = [f"会话：{_clean(session.get('title')) or '未命名会话'}",
            f"最近画布：{latest or ('未命名画布' if groups else '暂无画布')}"]
    completed, decisions, files, risks = [], [], [], []
    checks = []
    seen_files = set()
    statuses = set()
    missing_decision = False
    has_open_risks = False
    for canvas, node in entries:
        canvas_name = _clean(canvas.get("name")) or "未命名画布"
        label = _clean(node.get("label") or _field(node, "label")) or "未命名任务"
        context = f"{canvas_name} / {label}"
        status = node.get("status") or _field(node, "status")
        if issues.resolved(node):
            decisions.append(f"{context} · 已标记解决，保留原执行结果" +
                             ("，" + _clean(node["resolution"]["note"]) if node["resolution"].get("note") else ""))
            continue
        statuses.add(status)
        verification = node.get("verification") or _field(node, "verification")
        if status == "done":
            # Shell shortcuts can put raw command output into their handoff.
            # Use the task label for them and reserve space for deliverables.
            shell = node.get("cli") == "shell"
            summary = label if shell else _clean(_field(node, "summary")) or label
            summary = summary.removesuffix(" · 已完成")
            if (verification == "rechecked" or isinstance(node.get("recheck"), dict)):
                if "已复验" not in summary:
                    summary = "【已复验】" + summary
            elif verification == "passed":
                summary = "【验收通过】" + summary
            elif verification == "artifacts_checked":
                summary = "【产物已核验】" + summary
            target = checks if shell and verification not in ("passed", "rechecked", "artifacts_checked") else completed
            target.append(f"{canvas_name} / {summary}")

        decision = node.get("decision")
        if isinstance(decision, dict):
            action = _clean(decision.get("action"))
            reason = _clean(decision.get("reason"))
            if action and reason:
                decisions.append(f"{context} · {action}，{reason}")
            else:
                missing_decision = True

        paths = _field(node, "changed_files")
        for path in paths if isinstance(paths, list) else []:
            path = _file(path)
            if path and path not in seen_files:
                seen_files.add(path)
                files.append(path)

        reason = _clean(node.get("reason"))
        if status in ("failed", "blocked"):
            state = "失败" if status == "failed" else "阻塞"
            risks.append(f"{context}：{state}，{reason or '原因待补充'}")
        elif status == "review":
            risks.append(f"{context}：待人工确认")
        elif status in ("running", "queued"):
            state = "运行中" if status == "running" else "排队中"
            risks.append(f"{context}：{state}，结果待核实")
        open_risks = _field(node, "open_risks")
        for risk in open_risks if isinstance(open_risks, list) else []:
            risk = _clean(risk)
            if risk:
                has_open_risks = True
                risks.append(f"{context}：{risk}")

    completed.extend(checks)
    has_decision = bool(decisions)
    if missing_decision or not decisions:
        decisions.append("待补充明确决策及原因。")
    if not risks:
        risks.append("暂无已记录的失败、阻塞、待确认、运行中任务或开放风险。")
    next_steps = []
    if statuses.intersection(("failed", "blocked")):
        next_steps.append("排查失败或阻塞原因，核实后再继续。")
    if "review" in statuses:
        next_steps.append("人工确认待处理节点，并核实相关产物。")
    if statuses.intersection(("running", "queued")):
        next_steps.append("等待运行结束，再核实结果。")
    if has_open_risks:
        next_steps.append("逐项核实开放风险是否解除。")
    if entries and (missing_decision or not has_decision):
        next_steps.append("补充关键决策及原因。")
    if not next_steps:
        next_steps.append("核实已有完成记录与涉及文件后继续。" if completed
                          else "补充任务状态与完成记录后再交接。")

    sections = (
        _section("目标", goal, 280, 2),
        _section("执行完成", completed or ["暂无已完成记录。"], 700, 8),
        _section("关键决策", decisions, 520, 5),
        _section("涉及文件", files or ["暂无文件记录。"], 500, 12),
        _section("风险和待处理", risks, 680, 8),
        _section("下一步", next_steps, 320, 4),
    )
    return "# 主会话交接摘要\n\n" + "\n".join(sections)
