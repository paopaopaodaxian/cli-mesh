'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');
const scope = {window: {}};
vm.runInNewContext(fs.readFileSync(require.resolve('../web/delivery.js'), 'utf8'), scope);
const output = scope.window.nodeOutput;
const answer = '一'.repeat(399) + '🌐' + '二'.repeat(5000) + '\n最后一项';
const node = {cli: 'codex', status: 'done', delivery: {answer, truncated: false}};
const log = '[Codex] 调用工具\n' + Array.from('CLI_MESH_ANSWER_BEGIN\n\n' + answer).slice(0,4000).join('') + '…\n';

test('answer preview and copy use the full delivery independently of clipped log', () => {
  const view = output(node, {log}, false, false);
  assert.equal(view.visible, '一'.repeat(399) + '🌐');
  assert.equal(view.source, answer);
  assert.equal(view.partial, false);
  assert.match(view.notices.join(''), /日志已截断.*正文已完整/);
  assert.equal(output(node, {log}, false, true).visible, answer);
  const raw = output(node, {log}, true, true);
  assert.equal(raw.visible, log);
  assert.equal(raw.partial, true);
  assert.match(raw.notices.join(''), /4,000/);
});

test('a partial delivery stays partial after expanding, including when logs are unavailable', () => {
  const limited = {...node, delivery: {answer, truncated: true}};
  for (const data of [null, {error:'加载失败'}, {log_pruned:true}, {log_truncated:true}]) {
    const view = output(limited, data, false, true);
    assert.equal(view.partial, true);
    assert.equal(view.visible, answer);
    assert.match(view.notices.join(''), /正文已截断/);
    assert.equal(output(node, data, false, false).partial, false);
  }
});

test('short logs, natural ellipses, retention flags and pruned logs', () => {
  const task = {cli:'codex', status:'done'};
  const short = output(task, {log:'省略…\n'});
  assert.equal(short.long, false);
  assert.equal(short.partial, false);
  assert.equal(output(task, {log}).partial, true);
  assert.equal(output({cli:'shell'}, {log}).partial, false);
  assert.equal(output(task, {log_truncated:true, lines:['start','end']}).source, 'start\nend');
  assert.equal(output(task, {log_truncated:true, log:'short'}).partial, true);
  assert.equal(output(task, {log_pruned:true}).source, '');
  assert.match(output(task, {log_pruned:true}).notices.join(''), /回收/);
});

test('running logs show latest characters and retain the full current output', () => {
  const view = output({status:'running'}, {log:answer});
  assert.equal(view.visible, Array.from(answer).slice(-400).join(''));
  assert.equal(view.source, answer);
  assert.equal(view.live, true);
});
