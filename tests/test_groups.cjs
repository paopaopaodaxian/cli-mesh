const assert = require("node:assert/strict");
const test = require("node:test");

const projectDispatch = require("../web/dispatch.js");
const groupTasks = require("../web/groups.js");

const BASE = Date.UTC(2026, 0, 1);
const at = (minutes) => new Date(BASE + minutes * 60_000).toISOString();
const clone = structuredClone;

function task(id, minute, parent = null, agent = "codex") {
  return {
    node_id: id,
    type: "task",
    label: id,
    cli: "kimi",
    agent,
    status: "pending",
    created_at: at(minute),
    parent_node_id: parent,
  };
}

function canvas(id, tasks, { agent = "codex", root = false } = {}) {
  const nodes = tasks.map((item) => ({
    ...item,
    agent,
    parent_ids: item.parent_node_id ? [item.parent_node_id] : (root ? ["root"] : []),
  }));
  if (root) {
    nodes.unshift({
      node_id: "root",
      type: "root",
      label: "Root",
      cli: agent,
      agent,
      status: "done",
      created_at: at(-1),
      parent_ids: [],
    });
  }
  return { canvas_id: id, nodes };
}

function groupsFor(source, initiator = "codex") {
  const view = projectDispatch(source, initiator);
  return groupTasks(source, view);
}

function ids(groups) {
  return groups.flatMap((group) => group.tasks.map((item) => item.node_id));
}

function keys(groups) {
  return groups.map((group) => group.key);
}

function assertShape(source, groups) {
  assert.ok(Array.isArray(groups));
  for (const group of groups) {
    assert.equal(typeof group.title, "string");
    assert.ok(Array.isArray(group.tasks));
    assert.equal(
      group.key,
      JSON.stringify([source.canvas_id, group.tasks[0].node_id]),
    );
  }
}

for (const agent of ["codex", "agy"]) {
  for (const root of [false, true]) {
    test(`${agent} ${root ? "with" : "without"} root sorts tasks and splits at ten minutes`, () => {
      const source = canvas(
        `${agent}-${root}`,
        [task("c", 11), task("a", 0), task("b", 1)],
        { agent, root },
      );
      const groups = groupsFor(source, agent);
      assertShape(source, groups);
      assert.deepEqual(ids(groups), ["a", "b", "c"]);
      assert.deepEqual(groups.map((group) => group.tasks.length), [2, 1]);
      assert.deepEqual(keys(groups), [
        JSON.stringify([source.canvas_id, "a"]),
        JSON.stringify([source.canvas_id, "c"]),
      ]);
    });

    test(`${agent} returns an empty array for an empty task list (root=${root})`, () => {
      assert.deepEqual(groupsFor(canvas(`${agent}-empty-${root}`, [], { agent, root }), agent), []);
    });
  }
}

test("ordinary dependency chains split at eight tasks", () => {
  const tasks = Array.from({ length: 9 }, (_, index) =>
    task(`t${index + 1}`, index, index ? `t${index}` : null));
  const groups = groupsFor(canvas("cap-eight", tasks, { root: true }));
  assert.deepEqual(groups.map((group) => group.tasks.length), [8, 1]);
});

test("adjacent parallel siblings may extend a group to twelve tasks", () => {
  const tasks = Array.from({ length: 13 }, (_, index) =>
    task(`s${index + 1}`, index * 0.5, "root"));
  const source = canvas("parallel-twelve", tasks, { root: true });
  const groups = groupsFor(source);
  assertShape(source, groups);
  assert.deepEqual(groups.map((group) => group.tasks.length), [12, 1]);
  assert.deepEqual(ids(groups), tasks.map((item) => item.node_id));
});

test("an unordered 38-task dependency chain is neither lost nor duplicated", () => {
  const tasks = Array.from({ length: 38 }, (_, index) =>
    task(`t${String(index + 1).padStart(2, "0")}`, index * 2,
      index ? `t${String(index).padStart(2, "0")}` : null));
  const source = canvas("long-chain", tasks.reverse(), { root: true });
  const groups = groupsFor(source);
  const actual = ids(groups);
  assertShape(source, groups);
  assert.deepEqual(groups.map((group) => group.tasks.length), [8, 8, 8, 8, 6]);
  assert.equal(actual.length, 38);
  assert.equal(new Set(actual).size, 38);
  assert.deepEqual(actual, tasks.slice().reverse().map((item) => item.node_id));
});

test("dispatch and grouping leave their source data unchanged", () => {
  const source = canvas("immutable", [task("b", 1), task("a", 0)], { root: true });
  const original = clone(source);
  const view = projectDispatch(source, "codex");
  const originalView = clone(view);
  groupTasks(source, view);
  assert.deepEqual(source, original);
  assert.deepEqual(view, originalView);
});

test("same node IDs on different canvases produce different keys", () => {
  const first = canvas("canvas-a", [task("same", 0)]);
  const second = canvas("canvas-b", [task("same", 0)]);
  const firstGroups = groupsFor(first);
  const secondGroups = groupsFor(second);
  assert.notEqual(firstGroups[0].key, secondGroups[0].key);
  assert.equal(firstGroups[0].key, JSON.stringify(["canvas-a", "same"]));
  assert.equal(secondGroups[0].key, JSON.stringify(["canvas-b", "same"]));
});

test("status changes and tail appends preserve existing group keys", () => {
  const tasks = Array.from({ length: 9 }, (_, index) =>
    task(`t${index + 1}`, index, index ? `t${index}` : null));
  const source = canvas("stable-keys", tasks);
  const before = keys(groupsFor(source));
  const statusChanged = {
    ...source,
    nodes: source.nodes.map((item) => ({ ...item, status: "done" })),
  };
  assert.deepEqual(keys(groupsFor(statusChanged)), before);

  const appended = {
    ...source,
    nodes: [...source.nodes, task("t10", 9, "t9")],
  };
  const after = keys(groupsFor(appended));
  assert.deepEqual(after.slice(0, before.length), before);
});
