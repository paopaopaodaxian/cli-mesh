const test = require('node:test');
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const vm = require('node:vm');
const meshLayout = require('../web/layout.js');

function assertValidLayout(items, layout) {
  assert.ok(Number.isFinite(layout.width));
  assert.ok(Number.isFinite(layout.height));
  assert.ok(layout.width >= 0);
  assert.ok(layout.height >= 0);
  assert.ok(layout.boxes instanceof Map);
  assert.equal(layout.boxes.size, items.length);

  const boxes = [];
  for (const item of items) {
    const box = layout.boxes.get(item.id);
    assert.ok(box, `missing box for ${item.id}`);
    assert.ok(Number.isFinite(box.x));
    assert.ok(Number.isFinite(box.y));
    assert.ok(box.x >= 0);
    assert.ok(box.y >= 0);
    assert.equal(box.width, item.width);
    assert.equal(box.height, item.height);
    assert.ok(box.x + box.width <= layout.width);
    assert.ok(box.y + box.height <= layout.height);
    boxes.push({ id: item.id, ...box });
  }

  for (let i = 0; i < boxes.length; i += 1) {
    for (let j = i + 1; j < boxes.length; j += 1) {
      const a = boxes[i];
      const b = boxes[j];
      const separated = a.x + a.width <= b.x
        || b.x + b.width <= a.x
        || a.y + a.height <= b.y
        || b.y + b.height <= a.y;
      assert.ok(separated, `${a.id} overlaps ${b.id}`);
    }
  }
}

test('exports a CommonJS function and lays out an empty array', () => {
  assert.equal(typeof meshLayout, 'function');
  assert.deepEqual(meshLayout([]), {
    width: 0,
    height: 0,
    boxes: new Map(),
  });
});

test('uses the default horizontal and vertical gaps', () => {
  const items = [
    { id: 'root', parents: [], width: 10, height: 10 },
    { id: 'child', parents: ['root'], width: 20, height: 20 },
  ];

  const layout = meshLayout(items);

  assertValidLayout(items, layout);
  assert.equal(layout.width, 102);
  assert.equal(layout.height, 20);
  assert.deepEqual(layout.boxes.get('root'), {
    x: 0,
    y: 5,
    width: 10,
    height: 10,
  });
  assert.deepEqual(layout.boxes.get('child'), {
    x: 82,
    y: 0,
    width: 20,
    height: 20,
  });
});

test('uses longest-path columns, input order, and centered columns', () => {
  const items = [
    { id: 'a', parents: [], width: 20, height: 10 },
    { id: 'b', parents: [], width: 30, height: 20 },
    { id: 'c', parents: ['a'], width: 40, height: 30 },
    { id: 'd', parents: ['b', 'c'], width: 10, height: 40 },
  ];

  const layout = meshLayout(items, 7, 5);

  assertValidLayout(items, layout);
  assert.equal(layout.width, 94);
  assert.equal(layout.height, 40);
  assert.deepEqual(layout.boxes.get('a'), {
    x: 0,
    y: 2.5,
    width: 20,
    height: 10,
  });
  assert.deepEqual(layout.boxes.get('b'), {
    x: 0,
    y: 17.5,
    width: 30,
    height: 20,
  });
  assert.deepEqual(layout.boxes.get('c'), {
    x: 37,
    y: 5,
    width: 40,
    height: 30,
  });
  assert.deepEqual(layout.boxes.get('d'), {
    x: 84,
    y: 0,
    width: 10,
    height: 40,
  });
});

test('ignores duplicate parents, missing parents, and self references', () => {
  const items = [
    { id: 'a', parents: ['a'], width: 10, height: 10 },
    { id: 'b', parents: ['missing', 'missing'], width: 14, height: 12 },
    { id: 'c', parents: ['a', 'a', 'b'], width: 20, height: 20 },
    { id: 'd', parents: ['c', 'c'], width: 30, height: 30 },
  ];

  const layout = meshLayout(items, 4, 4);

  assertValidLayout(items, layout);
  assert.equal(layout.width, 72);
  assert.equal(layout.height, 30);
  assert.deepEqual(layout.boxes.get('a'), {
    x: 0,
    y: 2,
    width: 10,
    height: 10,
  });
  assert.deepEqual(layout.boxes.get('b'), {
    x: 0,
    y: 16,
    width: 14,
    height: 12,
  });
  assert.deepEqual(layout.boxes.get('c'), {
    x: 18,
    y: 5,
    width: 20,
    height: 20,
  });
  assert.deepEqual(layout.boxes.get('d'), {
    x: 42,
    y: 0,
    width: 30,
    height: 30,
  });
});

test('returns every node with bounded stable geometry for cycles', () => {
  const items = [
    { id: 'a', parents: ['b'], width: 20, height: 10 },
    { id: 'b', parents: ['a'], width: 30, height: 20 },
    { id: 'c', parents: ['a', 'missing'], width: 10, height: 30 },
    { id: 'd', parents: [], width: 40, height: 40 },
  ];
  const snapshot = JSON.stringify(items);

  const first = meshLayout(items, 6, 3);
  const second = meshLayout(items, 6, 3);

  assert.deepEqual(second, first);
  assert.equal(JSON.stringify(items), snapshot);
  assertValidLayout(items, first);
  assert.ok(first.width <= 100 + 6 * (items.length - 1));
  assert.ok(first.height <= 100 + 3 * (items.length - 1));
});

test('exposes the global function when CommonJS is unavailable', () => {
  const filename = require.resolve('../web/layout.js');
  const context = vm.createContext({});
  vm.runInContext(readFileSync(filename, 'utf8'), context, { filename });

  assert.equal(typeof context.meshLayout, 'function');
  const layout = context.meshLayout([
    { id: 'only', parents: [], width: 12, height: 8 },
  ]);
  assert.equal(layout.width, 12);
  assert.equal(layout.height, 8);
  assert.deepEqual({ ...layout.boxes.get('only') }, {
    x: 0,
    y: 0,
    width: 12,
    height: 8,
  });
});
