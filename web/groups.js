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

  const id = String(canvas.canvas_id == null ? "" : canvas.canvas_id);
  const name = typeof canvas.name === "string" ? canvas.name.trim() : "";
  const noisyName = /^(?:未命名(?:画布)?|画布(?:\s*#?\s*\d+)?|canvas(?:\s*#\s*\d+)?|untitled(?:\s+canvas)?)$/i;
  const useCanvasName = id !== "main" && !id.startsWith("turn_") && name &&
    name !== "main" && !name.startsWith("turn_") && !noisyName.test(name) && !/^画布\s*#\d+/.test(name);
  const groups = [];
  let current = [];

  const flush = () => {
    if (!current.length) return;
    const number = groups.length + 1;
    const first = current[0];
    const label = typeof first.label === "string" ? first.label.trim() : "";
    groups.push({
      key: JSON.stringify([canvas.canvas_id, first.node_id]),
      title: number === 1 && useCanvasName ? name : label || `任务组 ${number}`,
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
