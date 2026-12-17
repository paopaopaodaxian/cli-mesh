"use strict";
const assert = require("assert/strict");
const project = require("../web/dispatch.js");

const node = (node_id, cli, overrides = {}) => ({
  node_id,
  cli,
  label: node_id,
  parent_ids: [],
  status: "done",
  command: "do work",
  run_id: `run-${node_id}`,
  ...overrides,
});

function verify(canvas, initiator, expected) {
  const snapshot = JSON.stringify(canvas);
  const actual = project(canvas, initiator);
  const { parents, status, ...result } = actual;
  assert.deepStrictEqual(result, expected);
  assert.equal(status, expected.tasks.length === 0 ? "idle" : expected.done === expected.tasks.length ? "done" : "running");
  assert.equal(parents.size, actual.tasks.length);
  assert.strictEqual(actual.root, expected.root);
  actual.tasks.forEach((task, index) => assert.strictEqual(task, expected.tasks[index]));
  assert.strictEqual(JSON.stringify(canvas), snapshot);
}

const codex = node("codex", "Codex");
verify({ name: "Solo", nodes: [codex] }, "Codex", {
  root: null, tasks: [codex], entries: ["codex"], dependencies: 0, done: 1,
});

const root = node("root", "Antigravity", {
  label: "root", status: "running", command: "", run_id: "",
});
const a = node("a", "Codex", { parent_ids: ["root"] });
const b = node("b", "Codex", { parent_ids: ["root"] });
const summary = node("summary", "Codex", {
  parent_ids: ["a", "b"], status: "running",
});
verify({ name: "AGY", nodes: [root, a, b, summary] }, "Antigravity", {
  root, tasks: [a, b, summary], entries: ["a", "b"], dependencies: 2, done: 2,
});

verify({ name: "Empty", nodes: [] }, "Codex", {
  root: null, tasks: [], entries: [], dependencies: 0, done: 0,
});

const realRoot = node("root", "Antigravity", { label: "root", run_id: "executed-root" });
verify({ name: "Real root task", nodes: [realRoot] }, "Antigravity", {
  root: null, tasks: [realRoot], entries: ["root"], dependencies: 0, done: 1,
});

const custom = node("owner", "AGY", { run_id:"", command:"", layer:0 });
const worker = node("worker", "kimi", { parent_ids:["owner", "unknown"] });
const finish = node("finish", "shell", { parent_ids:["worker","worker","finish"], status:"failed" });
const graph = { nodes:[custom, worker, finish] };
const view = project(graph, "Antigravity");
assert.equal(view.root, custom);
assert.deepEqual(view.entries, ["worker"]);
assert.deepEqual(view.parents.get("finish"), ["worker"]);
assert.equal(view.dependencies, 1);
assert.equal(view.done, 1);
assert.equal(view.status, "failed");
finish.resolution = {resolved:true};
assert.equal(project(graph, "agy").status, "resolved");
assert.equal(project({nodes:[node("root", "kimi", {command:"",run_id:""})]}, "Codex").root, null);
