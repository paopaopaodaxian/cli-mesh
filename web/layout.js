function meshLayout(items, gapX = 72, gapY = 24) {
  const boxes = new Map();
  if (!items.length) return { width: 0, height: 0, boxes };

  const index = new Map(items.map((item, i) => [item.id, i]));
  const children = items.map(() => []);
  for (let i = 0; i < items.length; i++) {
    const seen = new Set();
    for (const id of items[i].parents) {
      const parent = index.get(id);
      if (parent === undefined || parent === i || seen.has(parent)) continue;
      seen.add(parent);
      children[parent].push(i);
    }
  }

  const state = new Uint8Array(items.length);
  const back = children.map(() => new Set());
  for (let start = 0; start < items.length; start++) {
    if (state[start]) continue;
    state[start] = 1;
    const stack = [[start, 0]];
    while (stack.length) {
      const top = stack[stack.length - 1];
      const parent = top[0];
      if (top[1] === children[parent].length) {
        state[parent] = 2;
        stack.pop();
        continue;
      }
      const child = children[parent][top[1]++];
      if (!state[child]) {
        state[child] = 1;
        stack.push([child, 0]);
      } else if (state[child] === 1) {
        back[parent].add(child);
      }
    }
  }

  const depth = new Array(items.length).fill(0);
  const indegree = new Array(items.length).fill(0);
  for (let parent = 0; parent < items.length; parent++) {
    for (const child of children[parent]) {
      if (!back[parent].has(child)) indegree[child]++;
    }
  }
  const queue = [];
  for (let i = 0; i < items.length; i++) if (!indegree[i]) queue.push(i);
  for (let head = 0; head < queue.length; head++) {
    const parent = queue[head];
    for (const child of children[parent]) {
      if (back[parent].has(child)) continue;
      depth[child] = Math.max(depth[child], depth[parent] + 1);
      if (!--indegree[child]) queue.push(child);
    }
  }

  const columns = [];
  for (let i = 0; i < items.length; i++) {
    (columns[depth[i]] ||= []).push(i);
  }
  const widths = columns.map(column =>
    Math.max(...column.map(i => items[i].width))
  );
  const heights = columns.map(column =>
    column.reduce((sum, i) => sum + items[i].height, 0) + gapY * (column.length - 1)
  );
  const height = Math.max(...heights);
  let x = 0;
  for (let c = 0; c < columns.length; c++) {
    let y = (height - heights[c]) / 2;
    for (const i of columns[c]) {
      boxes.set(items[i].id, { x, y, width: items[i].width, height: items[i].height });
      y += items[i].height + gapY;
    }
    x += widths[c] + gapX;
  }
  const width = widths.reduce((sum, value) => sum + value, 0) + gapX * (columns.length - 1);
  return { width, height, boxes };
}

if (typeof module !== "undefined") module.exports = meshLayout;
