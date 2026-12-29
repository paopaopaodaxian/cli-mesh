const test = require('node:test');
const assert = require('node:assert/strict');
const turnTasks = require('../web/turns.js');
const projectDispatch = require('../web/dispatch.js');

test('native calls stay on the source turn and Mesh dispatches use creation time',()=>{
  const times = ['2026-12-21T09:00:00Z','2026-12-21T09:01:00Z'];
  const turns = times.map(started_at=>({started_at}));
  const canvases = [
    {canvas_id:'turn_001',nodes:[
      {node_id:'root',cli:'Codex',created_at:times[0]},
      {node_id:'child',parent_ids:['root'],created_at:times[1]}]},
    {canvas_id:'main',nodes:[
      {node_id:'cli',created_at:times[1]},
      {node_id:'early',created_at:'2026-12-20T09:00:00Z'},
      {node_id:'unknown'}]}];
  const {groups,unassigned} = turnTasks(turns,canvases,c=>projectDispatch(c,'Codex'));
  assert.deepEqual(groups.map(g=>g.map(x=>x.node.node_id)),[['child'],['cli']]);
  assert.equal(groups[0][0].byTime,false);
  assert.equal(groups[1][0].byTime,true);
  assert.deepEqual(unassigned.map(x=>x.node.node_id),['early','unknown']);
});
