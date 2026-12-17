const test = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');
const scope = vm.createContext({});
for (const file of ['layout','groups','dispatch','scene','board']) {
  vm.runInContext(fs.readFileSync(require.resolve('../web/'+file+'.js'),'utf8'),scope);
}

function source(id, length) {
  const nodes = Array.from({length},(_,i)=>({
    node_id:String(i), label:'task '+i, parent_ids:i?[String(i-1)]:[],
    created_at:new Date(Date.UTC(2026,0,1,0,i*2)).toISOString(),
    status:'done', cli:'kimi'
  }));
  return {canvas_id:id,nodes};
}

for (const initiator of ['Codex','Antigravity']) {
  test(initiator+' keeps cross-group edges, dispatches and duplicate source-local IDs',()=>{
    const a=source('a',20),b=source('b',2);
    a.nodes[8].status='failed';
    const detail={session:{initiator},canvases:[a,b]};
    const before=JSON.stringify(detail);
    const board=scope.sessionBoard(detail);
    assert.equal(board.groups.length,4);
    assert.equal(new Set(board.groups.map(g=>g.title)).size,4);
    for(const g of board.groups) assert.match(g.title,/^第 \d+ 组$/);
    for(const open of [()=>false,g=>g.issues.length>0,()=>true]){
      const s=scope.meshScene(board.groups,open);
      assert.equal(s.links.filter(l=>l.dispatch&&!l.rail).length,2);
      assert.equal(s.links.filter(l=>!l.dispatch).length,
        2+board.groups.filter(open).reduce((n,g)=>n+g.tasks.length-1,0));
      assert.equal(s.nodes.size,board.groups.filter(open).reduce((n,g)=>n+g.tasks.length,0));
      for (const g of board.groups) {
        const box=g.box;
        assert.ok(box.x>0 && box.y>=0 && box.x+box.width<=s.width && box.y+box.height<=s.height);
        for (const other of board.groups) {
          if (g===other) continue;
          const q=other.box;
          assert.ok(box.x+box.width<=q.x || q.x+q.width<=box.x || box.y+box.height<=q.y || q.y+q.height<=box.y);
        }
        for (const [parent] of g.edges) {
          assert.ok(board.groups.find(x=>x.tasks.includes(parent)).box.x < box.x);
        }
      }
      assert.ok(s.links.every(l=>!/(?:NaN|undefined|Infinity)/.test(l.d)));
    }
    assert.equal(JSON.stringify(detail),before);
  });
}
test('many independent dispatches use horizontal space with no invented dependencies',()=>{
  const canvases=Array.from({length:21},(_,i)=>source(String(i),1));
  const {groups}=scope.sessionBoard({session:{initiator:'Codex'},canvases});
  const s=scope.meshScene(groups,()=>false);
  assert.equal(s.links.filter(l=>!l.dispatch).length,0);
  assert.ok(s.width>s.height*2);
  assert.equal(s.links.filter(l=>!l.rail).length,21);
});
