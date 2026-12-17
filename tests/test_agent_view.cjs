"use strict";
const assert = require("node:assert/strict");
const view = require("../web/agent.js");
const spawn = {
  command: "function_call(spawn_agent)",
  prompt: "gAAAAA" + "A".repeat(150),
  log_tail: ['{"task_name":"/root/alpha"}'],
  agent_phase: "dispatched",
  status: "running"
};
assert.deepEqual(view(spawn), {
  label: "已派发", opaque: true, prompt: "原始任务指令不可读", summary: "等待子代理返回"
});
assert.equal(view({...spawn, agent_phase:"returned", log_tail:["检查通过"]}).summary, "检查通过");
assert.equal(view({...spawn, agent_phase:"running"}).label, "执行中");
assert.equal(view({...spawn, agent_phase:"unknown"}).label, "未见返回");
assert.equal(view({...spawn, agent_phase:"failed"}).label, "失败");
assert.equal(view({...spawn, run_id:"real"}), null);
assert.equal(view({cli:"kimi", command:"kimi --prompt spawn_agent"}), null);
assert.equal(view({cli:"shell", command:"echo hello"}), null);
const agy = {cli:"subagent:research", prompt:"检查排版\nconst x = 2", status:"done"};
assert.equal(view(agy).label, "已返回");
assert.equal(view(agy).prompt, agy.prompt);
assert.equal(view({...agy, prompt:""}).prompt,"未记录任务说明");
