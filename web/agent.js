"use strict";

function agentView(node) {
  if (!node || typeof node !== "object" || node.run_id) return null;

  const command = typeof node.command === "string" ? node.command.trim() : "";
  const call = /^function_call\(\s*([^\s()]+)\s*\)$/i.exec(command);
  const name = call ? call[1].toLowerCase() : "";
  const codexAgent = name === "spawn_agent" || name.endsWith("__spawn_agent");
  const cli = typeof node.cli === "string" ? node.cli.trim().toLowerCase() : "";
  if (!codexAgent && !cli.startsWith("subagent:")) return null;

  const labels = {
    dispatched: "已派发",
    running: "执行中",
    returned: "已返回",
    failed: "失败",
    unknown: "未见返回"
  };
  const statusPhases = {done: "returned", failed: "failed", running: "running"};
  const rawPhase = typeof node.agent_phase === "string" ? node.agent_phase.trim().toLowerCase() : "";
  const status = typeof node.status === "string" ? node.status.trim().toLowerCase() : "";
  const phase = Object.prototype.hasOwnProperty.call(labels, rawPhase)
    ? rawPhase : statusPhases[status] || "unknown";
  const label = labels[phase];

  function isOpaque(value) {
    if (value.length >= 40 && /^gAAAAA[A-Za-z0-9_-]+={0,2}$/.test(value)) return true;
    return value.length >= 64 && value.length % 4 !== 1 &&
      /^[A-Za-z0-9+/_-]+={0,2}$/.test(value);
  }

  const rawPrompt = node.prompt == null ? "" : String(node.prompt).trim();
  const opaque = isOpaque(rawPrompt);
  const prompt = opaque ? "原始任务指令不可读" : rawPrompt || "未记录任务说明";

  function isReceipt(value) {
    try {
      const parsed = JSON.parse(value);
      if (!parsed || typeof parsed !== "object" || Array.isArray(parsed) ||
          !Object.prototype.hasOwnProperty.call(parsed, "task_name")) return false;
      const receiptKeys = new Set(["task_name", "status", "ok", "success", "id", "call_id", "run_id",
        "conversationId", "conversation_id", "agent_id"]);
      return Object.keys(parsed).every(key => receiptKeys.has(key));
    } catch (_) {
      return false;
    }
  }

  let summary = "";
  const tail = Array.isArray(node.log_tail) ? node.log_tail : [];
  for (const line of tail) {
    if (typeof line !== "string") continue;
    const value = line.trim();
    if (value && !isOpaque(value) && !isReceipt(value)) {
      summary = value;
      break;
    }
  }
  if (!summary && rawPrompt && !opaque) summary = rawPrompt;
  if (!summary) summary = phase === "dispatched" || phase === "running" ? "等待子代理返回" : label;

  return {label, prompt, opaque, summary};
}

if (typeof module !== "undefined") module.exports = agentView;
