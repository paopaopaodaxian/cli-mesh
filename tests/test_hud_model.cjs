"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const { select, leaves, transitions, flag } = require("../web/hud-model.js");
const now = 1800000000000;
function node(id, state = "run", changes = {}) {
  return { id, agent: "codex", project: "同名", state, updatedAt: now, startedAt: now - 70, ...changes };
}
const group = (id, state, children = [], changes = {}) => ({ ...node(id, state, changes), children });
const ids = (a) => a.map((x) => x.id);
test("Completed controllers collapse, then leave three until ten minutes, except pins", () => {
  const groups = [1, 2, 3, 4].map((i) => group(String(i), "done", [], { endedAt: now - i }));
  const shown = (time, pins = []) => ids(select(groups, { now: now + time, pins }).shown);
  assert.deepEqual(shown(0), ["1", "2", "3", "4"]);
  assert.deepEqual(shown(30000), ["1", "2", "3"]);
  assert.deepEqual(shown(600000), []);
  assert.deepEqual(shown(600000, ["4"]), ["4"]);
  assert.deepEqual(ids(select([group("solo", "run"), ...groups], { now: now + 30000 }).shown), ["solo"]);
  assert.equal(select([group("unknown", "unknown", [], { idle: true })], { now }).shown.length, 0);
});
test("Preserve slots, prioritize unresolved work over pins, limit to four", () => {
  const many = Array.from({ length: 8 }, (_, i) => group("g" + i, "run"));
  const previous = ["g2", "g6", "g0", "g7"];
  let opts = { now, previous, pins: previous };
  assert.deepEqual(ids(select(many, opts).shown), previous);
  many[1].children.push(node("check", "verify"));
  let view = select(many, opts);
  assert.deepEqual(ids(view.shown), ["g2", "g6", "g0", "g1"]);
  assert.equal(view.more.length, 4);
  assert.equal(view.all.length, 8);
  assert.equal(flag(many[1], now), "verify");
});
test("Six children with one failure, queued sibling, completed worker and manual folding", () => {
  const g = group("main", "run", [
    node("a"),
    node("b"),
    node("c"),
    node("d", "done"),
    node("e", "queue"),
    node("f", "error"),
  ]);
  assert.deepEqual(ids(leaves(g, now).visible), ["a", "b", "f"]);
  assert.equal(leaves(g, now).extra, 2);
  assert.equal(
    leaves(g, now, new Set(["d"])).visible.some((a) => a.id === "d"),
    true,
  );
  assert.equal(leaves(group("main", "merge", [node("a", "done")]), now).visible.length, 0);
});
test("No boot or wake replay, correct simultaneous endpoints and immediate completions", () => {
  const groups = [group("a", "run", [node("a/d")]), group("b", "run", [node("b/d")])];
  const events = (a, b, age = 1000) => transitions(a, b, now - age, now).map((e) => [e.kind, e.from, e.to]);
  assert.deepEqual(events(null, groups), []);
  assert.deepEqual(events([], groups, 600000), []);
  assert.deepEqual(events([], groups), [
    ["create", "a", "a/d"],
    ["create", "b", "b/d"],
  ]);
  assert.deepEqual(events(groups, groups), []);
  const finished = [group("a", "done", [node("a/d", "done")])];
  assert.deepEqual(events(groups, finished), [["reply", "a/d", "a"]]);
  assert.deepEqual(events([], finished), [
    ["create", "a", "a/d"],
    ["reply", "a/d", "a"],
  ]);
  assert.deepEqual(
    events([], [group("old", "done", [node("past", "done", { startedAt: now - 60000 })])]),
    [],
  );
});
test("Only attach a handoff to a source within the same group", () => {
  const d = node("d", "run", { agent: "deepseek" }),
    k = node("k", "run", { agent: "kimi", handoffFrom: "d" });
  const old = group("g", "run", [d]);
  const next = group("g", "run", [{ ...d, state: "passed" }, k]);
  const actions = (after) => transitions([old], [after], now - 100, now).map((e) => [e.kind, e.from, e.to]);
  assert.deepEqual(actions(next), [["handoff", "d", "k"]]);
  assert.deepEqual(actions(group("other", "run", [k])), [["create", "other", "k"]]);
});

test("Queued tasks launch exactly once when a worker starts", () => {
  const queue = [group("a", "run", [node("a/x", "queue")])];
  const working = [group("a", "run", [node("a/x", "run")])];
  assert.deepEqual(transitions([], queue, now - 100, now), []);
  assert.deepEqual(
    transitions(queue, working, now - 100, now).map((e) => e.kind),
    ["create"],
  );
  assert.deepEqual(transitions(working, working, now - 100, now), []);
});
