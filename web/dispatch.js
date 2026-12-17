"use strict";

// This projection is deliberately separate from the scheduler's dependency graph.
function projectDispatch(canvas, initiator) {
  const nodes = Array.isArray(canvas.nodes) ? canvas.nodes : [];
  const cli = value => {
    const key = String(value || "").trim().toLowerCase();
    return key === "agy" ? "antigravity" : key;
  };
  const owner = cli(initiator);
  const roots = nodes.filter(n => !n.run_id && !n.command && !n.parent_ids?.length &&
    ((owner && cli(n.cli) === owner && !n.layer) || (n.node_id === "root" && !n.cli)));
  const root = roots.find(n => n.node_id === "root") || (roots.length === 1 ? roots[0] : null);
  const tasks = nodes.filter(n => n !== root);
  const ids = new Set(tasks.map(n => n.node_id));
  const entries = [];
  const parents = new Map();
  let dependencies = 0;
  for (const n of tasks) {
    const list = [...new Set(Array.isArray(n.parent_ids) ? n.parent_ids : [])]
      .filter(id => ids.has(id) && id !== n.node_id);
    parents.set(n.node_id, list);
    dependencies += list.length;
    if (!list.length) entries.push(n.node_id);
  }
  const done = tasks.filter(n => n.status === "done").length;
  const pending = nodes.filter(n => !n.resolution?.resolved);
  const status = ["running","review","queued","failed","blocked","unknown"].find(s => pending.some(n => n.status === s))
    || (nodes.some(n => n.resolution?.resolved && ["failed","blocked"].includes(n.status)) ? "resolved"
        : tasks.length && done === tasks.length ? "done" : "idle");
  return {root, tasks, entries, parents, dependencies, done, status};
}

if (typeof module !== "undefined" && module.exports) module.exports = projectDispatch;
