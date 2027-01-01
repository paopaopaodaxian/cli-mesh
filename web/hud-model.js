"use strict";

// Pure selection and event logic. A task belongs to exactly one conversation,
// even when two controllers use the same provider and the same display name.
const MeshHUD = (() => {
  const active = new Set(["run", "merge", "queue"]);
  const attention = new Set(["wait", "error", "verify", "unknown"]);
  const ended = new Set(["done", "stop", "passed"]);
  const labels = {
    run: "运行中",
    merge: "汇总中",
    queue: "排队中",
    wait: "待确认",
    error: "执行异常",
    verify: "验收异常",
    stop: "已停止",
    unknown: "状态未知",
    done: "已完成",
    passed: "已转交",
  };
  const importance = ["verify", "error", "wait", "unknown"];
  const age = (row, now) => now - (row.endedAt || row.updatedAt || row.startedAt || 0);
  // Old imports with ambiguous outcomes remain inspectable from the overview.
  function needsAttention(row, now) {
    if (row.idle || !attention.has(row.state)) return false;
    if (row.state === "wait") return true;
    return age(row, now) < (row.state === "unknown" ? 600000 : 86400000);
  }
  function flag(g, now) {
    const pending = [g, ...g.children].filter((a) => needsAttention(a, now));
    return importance.find((s) => pending.some((a) => a.state === s));
  }
  function summarize(g, now) {
    const problem = flag(g, now);
    const working = active.has(g.state) || g.children.some((a) => active.has(a.state));
    return { g, problem, working, stamp: g.endedAt || g.updatedAt || g.startedAt || 0 };
  }
  function select(groups, { now = Date.now(), pins = [], previous = [], focus = null } = {}) {
    const rows = groups.map((g) => summarize(g, now));
    const busy = rows.filter((r) => r.problem || r.working);
    const recent = rows.filter(
      (r) => !r.working && !r.problem && ended.has(r.g.state) && now - r.stamp < 30000,
    );
    const done = rows.filter((r) => r.g.state === "done").sort((a, b) => b.stamp - a.stamp);
    const idle = !busy.length && !recent.length && done.length && now - done[0].stamp < 600000;
    const keep = new Set([...busy, ...recent, ...(idle ? done.slice(0, 3) : [])]);
    // Pick by urgency first, then preserve the positions of survivors.
    const rank = (r) => (r.problem ? 0 : pins.includes(r.g.id) ? 1 : r.working ? 2 : 3);
    const order = (a, b) => rank(a) - rank(b) || b.stamp - a.stamp;
    const eligible = rows.filter((r) => keep.has(r) || pins.includes(r.g.id));
    const selected = eligible.sort(
      (a, b) =>
        Number(b.g.id === focus) - Number(a.g.id === focus) ||
        rank(a) - rank(b) ||
        Number(previous.includes(b.g.id)) - Number(previous.includes(a.g.id)) ||
        b.stamp - a.stamp,
    );
    const chosen = selected.slice(0, 4).map((r) => r.g);
    const index = (id) => (previous.includes(id) ? previous.indexOf(id) : Infinity);
    chosen.sort((a, b) => index(a.id) - index(b.id));
    return { shown: chosen, more: selected.slice(4).map((r) => r.g), all: rows.sort(order).map((r) => r.g) };
  }
  function leaves(g, now, held = new Set()) {
    const children = g.children.filter(
      (a) => active.has(a.state) || needsAttention(a, now) || held.has(a.id),
    );
    const rank = (a) => (held.has(a.id) ? 0 : needsAttention(a, now) ? 1 : 2);
    const top = children
      .slice()
      .sort((a, b) => rank(a) - rank(b))
      .slice(0, 3);
    return { visible: children.filter((a) => top.includes(a)), extra: Math.max(0, children.length - 3) };
  }
  function transitions(before, after, since, now) {
    if (!before || now - since > 15000 || now < since) return [];
    const previous = new Map(before.map((g) => [g.id, g])),
      events = [];
    for (const group of after) {
      const prior = new Map((previous.get(group.id)?.children || []).map((a) => [a.id, a]));
      for (const child of group.children) {
        const old = prior.get(child.id);
        const fresh = !old || !!(old.runId && child.runId && child.runId !== old.runId);
        const push = (kind, from, to) =>
          events.push({ group: group.id, kind, from, to, child: child.id, run: child.runId });
        const stamp = child.startedAt || child.updatedAt || 0;
        const sent =
          (fresh && (active.has(child.state) || stamp >= since - 1500)) ||
          (old?.state === "queue" && child.state === "run");
        if (sent && child.state !== "queue" && child.state !== "passed") {
          if (child.handoffFrom && group.children.some((k) => k.id === child.handoffFrom)) {
            push("handoff", child.handoffFrom, child.id);
          } else push("create", group.id, child.id);
        }
        if (
          ["wait", "done", "error", "verify"].includes(child.state) &&
          (sent || (!fresh && old && active.has(old.state)))
        ) {
          push("reply", child.id, group.id);
        }
      }
    }
    return events;
  }
  return { select, leaves, flag, active, attention, labels, transitions };
})();
if (typeof module !== "undefined") module.exports = MeshHUD;
