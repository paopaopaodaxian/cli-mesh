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

function task(id,label,at,status,parents=[]) {
  return {node_id:id,label,parent_ids:parents,created_at:at,status,cli:'kimi'};
}
function at(hour,minute) {
  return new Date(Date.UTC(2026,0,1,hour,minute)).toISOString();
}
function boxesByLabel(detail,open) {
  const board=scope.sessionBoard(detail);
  const scene=scope.meshScene(board.groups,open);
  const boxes=new Map();
  for (const g of board.groups) {
    for (const t of g.tasks) {
      boxes.set(t.label,{title:g.title,box:{x:g.box.x,y:g.box.y,width:g.box.width,height:g.box.height}});
    }
  }
  return {board,boxes,scene};
}
function precedes(a,b) {
  return a.box.x<b.box.x || (a.box.x===b.box.x && a.box.y<b.box.y);
}

test('group numbers and scene order follow start time, not liveness or input order',()=>{
  const early=task('early','early',at(16,34),'done');
  const detail=status=>({
    session:{initiator:'Codex'},
    canvases:[
      {canvas_id:'late',nodes:[task('late','late',at(16,47),status)]},
      {canvas_id:'early',nodes:[early]}
    ]
  });
  const expanded={},collapsed={};
  for (const status of ['running','done']) {
    const open=boxesByLabel(detail(status),()=>true);
    const a=open.boxes.get('early'),b=open.boxes.get('late');
    assert.equal(a.title,'第 01 组');
    assert.equal(b.title,'第 02 组');
    assert.ok(a.box.x+a.box.width<=b.box.x,'01 sits left of 02 when expanded');
    expanded[status]={a:a.box,b:b.box};

    const closed=boxesByLabel(detail(status),()=>false);
    const c=closed.boxes.get('early'),d=closed.boxes.get('late');
    assert.equal(c.title,'第 01 组');
    assert.equal(d.title,'第 02 组');
    if (c.box.x===d.box.x) assert.ok(c.box.y<d.box.y,'01 sits above 02 in the same column');
    else assert.ok(precedes(c,d));
    collapsed[status]={a:c.box,b:d.box};
  }
  assert.deepEqual(expanded.running,expanded.done);
  assert.deepEqual(collapsed.running,collapsed.done);
});

test('interleaved A-B-A groups follow group numbers and keep real dependencies',()=>{
  const detail={
    session:{initiator:'Codex'},
    canvases:[
      {canvas_id:'B',nodes:[task('b','B-mid',at(16,7),'done')]},
      {canvas_id:'A',nodes:[
        task('a1','A-early',at(16,0),'done'),
        task('a2','A-late',at(16,15),'done',['a1'])
      ]}
    ]
  };
  for (const open of [()=>true,()=>false]) {
    const {board,boxes,scene}=boxesByLabel(detail,open);
    assert.equal(board.groups.length,3);
    const first=boxes.get('A-early'),middle=boxes.get('B-mid'),last=boxes.get('A-late');
    assert.equal(first.title,'第 01 组');
    assert.equal(middle.title,'第 02 组');
    assert.equal(last.title,'第 03 组');
    assert.ok(precedes(first,middle));
    assert.ok(precedes(middle,last));
    const deps=scene.links.filter(l=>!l.dispatch);
    assert.deepEqual(Array.from(deps,l=>l.label),['A-early → A-late']);
  }
});

test('a turn keeps its own flow without treating earlier dependencies as direct dispatches',()=>{
  const a=source('main',4), b=source('other',2);
  const detail={session:{initiator:'Antigravity'},canvases:[a,b]};
  const before=JSON.stringify(detail);
  const members=new Set([a.nodes[2],a.nodes[3],b.nodes[0],b.nodes[1]]);
  const board=scope.sessionBoard(detail,members);
  assert.equal(board.count,4);
  assert.equal(board.entries,1);
  assert.equal(board.external,1);
  assert.equal(board.dependencies,2);
  const scene=scope.meshScene(board.groups,()=>true);
  assert.equal(scene.links.filter(l=>l.dispatch&&!l.rail).length,1);
  assert.equal(scene.links.filter(l=>!l.dispatch).length,2);
  assert.deepEqual(new Set(scene.nodes.keys()),members);
  const full=scope.sessionBoard(detail);
  assert.equal(full.count,6);
  assert.equal(full.dependencies,4);
  assert.equal(full.external,0);
  assert.equal(JSON.stringify(detail),before);
});

test('turn flow preserves parallel branches and joins when expanded',()=>{
  const tasks=[[],[],[],[],[],[3,4],[3,4,5],[],[7],[7,8]].map((parents,i)=>
    task(String(i),'task '+i,at(12, i<2 ? 0 : i<7 ? 12 : 27),
      i===4?'failed':i===5||i===6?'blocked':'done',parents.map(String)));
  const detail={session:{initiator:'Codex'},canvases:[{canvas_id:'main',nodes:tasks}]};
  const board=scope.sessionBoard(detail,new Set(tasks));
  assert.equal(board.groups.length,3);
  assert.equal(board.entries,6);
  assert.equal(board.dependencies,8);
  assert.equal(scope.meshScene(board.groups,()=>false).nodes.size,0);
  const scene=scope.meshScene(board.groups,()=>true);
  assert.equal(scene.nodes.size,10);
  assert.equal(scene.links.filter(l=>l.dispatch&&!l.rail).length,6);
  assert.equal(scene.links.filter(l=>!l.dispatch).length,8);
});
