"use strict";

// Source graphs are independent. Place short, disconnected branches in racks
// under a shared dispatch line; never infer a dependency from the display order.
function meshScene(groups, expanded) {
  const owner = {x:0,width:198,height:144,color:"#7569db"};
  const boxes=[owner], links=[], nodes=new Map(), membership=new Map();
  const bySource=new Map();
  for (const g of groups) {
    g.open=expanded(g);
    g.local=meshLayout(g.open?g.tasks.map(t=>({
      id:t.node_id,parents:g.parents.get(t.node_id),width:266,height:202
    })):[],60,20);
    g.width=g.local.width ? g.local.width+32 : 298;
    g.height=g.local.height?g.local.height+102:124;
    for(const task of g.tasks) membership.set(task,g);
    if(!bySource.has(g.source)) bySource.set(g.source,[]);
    bySource.get(g.source).push(g);
  }
  const racks=[];
  for (const parts of bySource.values()) {
    const items=parts.map(g=>({id:g.key,width:g.width,height:g.height,
      parents:g.edges.map(([p])=>membership.get(p).key)}));
    if (parts.length>1 && items.some(item=>item.parents.length)) {
      racks.push({parts,layout:meshLayout(items,76,22)});
    } else {
      for (const g of parts) {
        const last=racks.at(-1);
        if (!g.open && last?.compact && last.parts.length<3) last.parts.push(g);
        else racks.push({parts:[g],compact:!g.open});
      }
    }
  }
  for (const rack of racks) {
    rack.layout ||= meshLayout(rack.parts.map(g=>({id:g.key,parents:[],width:g.width,height:g.height})),72,22);
  }
  const height=Math.max(owner.height,...racks.map(r=>r.layout.height))+48;
  owner.y=(height-owner.height)/2+20;
  let width=owner.width;
  for (const rack of racks) {
    const left=width+76, top=(height-rack.layout.height)/2+20;
    for (const g of rack.parts) {
      const b=rack.layout.boxes.get(g.key);
      const color=g.live?"#6386eb":g.issues.length?"#ec8492":"#b8c5da";
      g.box={x:left+b.x,y:top+b.y,width:g.width,height:g.height,color,group:g};
      boxes.push(g.box);
      for (const task of g.tasks) {
        const b=g.local.boxes.get(task.node_id);
        if (b) {
          const node={...b,x:g.box.x+16+b.x,y:g.box.y+86+b.y,
            color:task.status==="running"?"#4465e2":g.issues.includes(task)?"#de687a":"#f4f6fb"};
          nodes.set(task,node);
          boxes.push(node);
        }
      }
    }
    width=left+rack.layout.width;
  }
  const center=b=>b.y+b.height/2;
  const port=t=>nodes.get(t)||membership.get(t).box;
  function connect(p,t) {
    const a=port(p),b=port(t),x=a.x+a.width,y=center(a),x2=b.x,y2=center(b);
    const same=membership.get(p)===membership.get(t);
    const rail=same?membership.get(t).box.y+76:31;
    let d;
    if (x2-x>150 || x2<=x) {
      // Long edges pass above intermediate cards.
      d='M'+x+' '+y+' h24 V'+rail+' H'+(x2-24)+' V'+y2+' H'+x2;
    } else {
      const mid=(x+x2)/2;
      d='M'+x+' '+y+' C'+mid+' '+y+' '+mid+' '+y2+' '+x2+' '+y2;
    }
    links.push({d,x:x2,y:y2,status:t.status,label:p.label+" → "+t.label});
  }
  const start=owner.x+owner.width;
  const trunks=[];
  for (const g of groups) {
    const entries=new Set(g.entries);
    const local=new Map(g.tasks.map(t=>[t.node_id,t]));
    for (const t of g.tasks) {
      if (entries.has(t.node_id)) {
        const b=port(t);
        trunks.push({x:b.x,y:center(b),bend:g.box.x-38,label:t.label});
      }
      if (g.open) for(const id of g.parents.get(t.node_id)) connect(local.get(id),t);
    }
    for (const [p,t] of g.edges) connect(p,t);
  }
  const first=start+38;
  const spans=trunks.some(t=>t.bend!==first);
  // A single shared rail avoids painting the same dashes once per branch.
  if (trunks.length) {
    const bends=Array.from(new Set(trunks.map(t=>t.bend)));
    let d='M'+start+' '+center(owner)+' H'+first;
    if (spans) d+=' V10 H'+Math.max(...bends);
    for(const bend of bends) {
      const ys=trunks.filter(t=>t.bend===bend).map(t=>t.y);
      ys.push(spans?10:center(owner));
      d+=' M'+bend+' '+Math.min(...ys)+' V'+Math.max(...ys);
    }
    links.push({d,dispatch:true,rail:true});
  }
  for (const t of trunks) {
    links.push({...t,d:'M'+t.bend+' '+t.y+' H'+t.x,dispatch:true});
  }
  return {boxes,links,nodes,width,height,owner};
}
