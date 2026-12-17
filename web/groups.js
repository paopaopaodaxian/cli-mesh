"use strict";

function groupTasks(canvas, view) {
  const minute = 60 * 1000;
  const parents = view.parents instanceof Map ? view.parents : new Map();
  const time = task => {
    const value = task.created_at;
    const parsed = typeof value === "number" ? value : Date.parse(value);
    return Number.isFinite(parsed) ? parsed : 0;
  };
  const parentKey = task => JSON.stringify(
    Array.from(parents.get(task.node_id) || [], id => String(id)).sort()
  );
  const tasks = (view.tasks || []).map((task, index) => ({ task, index })).sort((a, b) => {
    const difference = time(a.task) - time(b.task);
    if (difference) return difference;
    if (a.task.node_id < b.task.node_id) return -1;
    if (a.task.node_id > b.task.node_id) return 1;
    return a.index - b.index;
  }).map(entry => entry.task);

  const groups = [];
  let current = [];

  const flush = () => {
    if (!current.length) return;
    const number = groups.length + 1;
    const first = current[0];
    groups.push({
      key: JSON.stringify([canvas.canvas_id, first.node_id]),
      title: `任务组 ${number}`,
      tasks: current
    });
    current = [];
  };

  for (const task of tasks) {
    if (current.length) {
      const previous = current[current.length - 1];
      const gap = time(task) - time(previous);
      const siblings = gap >= 0 && gap < minute && parentKey(task) === parentKey(previous);
      const full = current.length >= 8 && (!siblings || current.length >= 12);
      if (gap >= 10 * minute || full) flush();
    }
    current.push(task);
  }
  flush();
  return groups;
}

if(typeof module!=="undefined")module.exports=groupTasks;
