"use strict";

// A view over source records. Never rewrite scheduler IDs or edges.
function sessionBoard(detail, included = null) {
  const groups = [];
  let count = 0, entries = 0, dependencies = 0, external = 0;
  for (const source of detail.canvases || []) {
    const view = projectDispatch(source, detail.session.initiator);
    // Filter after resolving parents in the original canvas. A task whose parent
    // belongs to another turn must not appear as a new controller dispatch.
    if (included) {
      view.tasks = view.tasks.filter(task=>included.has(task));
      if (!view.tasks.length) continue;
    }
    count += included ? view.tasks.length : source.nodes.length;
    entries += view.tasks.filter(task=>!view.parents.get(task.node_id).length).length;
    const parts = groupTasks(source, view);
    if (!parts.length && view.root) {
      parts.push({key:JSON.stringify([source.canvas_id, null]), title:source.name, tasks:[]});
    }
    const byId = new Map(view.tasks.map(n => [n.node_id,n]));
    for (const [index, part] of parts.entries()) {
      const ids = new Set(part.tasks.map(n => n.node_id));
      const edges = [], local = new Map();
      for (const task of part.tasks) {
        const parents = view.parents.get(task.node_id);
        local.set(task.node_id, parents.filter(id => ids.has(id)));
        for (const id of parents) {
          if (!byId.has(id)) { external++; continue; }
          dependencies++;
          if (!ids.has(id)) edges.push([byId.get(id), task]);
        }
      }
      const root = index === 0 ? view.root : null;
      const records = root ? [root, ...part.tasks] : part.tasks;
      const live = ["running","review","queued"].find(s=>records.some(n=>n.status===s));
      const issues = records.filter(n=>["failed","blocked"].includes(n.status) && !n.resolution?.resolved);
      const done = part.tasks.filter(n=>n.status==="done").length;
      const status = live || (issues.length ? "failed" : records.some(n=>n.status==="unknown") ? "unknown" :
        done === part.tasks.length ? (done ? "done" : "idle") : "resolved");
      const stamp = Math.max(0,...records.map(n=>Date.parse(n.created_at)||0));
      const start = Math.min(...records.map(n=>Date.parse(n.created_at)||stamp));
      const end = Math.max(stamp,...records.map(n=>Date.parse(n.finished_at || n.ended_at)||0));
      groups.push({...part, start, end, source, root, live, issues, done, status, stamp, edges,
        entries:[...ids].filter(id=>!view.parents.get(id).length), parents:local});
    }
  }
  groups.sort((a,b)=>a.start-b.start || a.key.localeCompare(b.key));
  groups.forEach((g,i)=>g.title="第 "+String(i+1).padStart(2,"0")+" 组");
  const defaultGroup=[...groups].reverse().find(g=>g.live) || groups.at(-1) || null;
  return {groups, defaultGroup, count, entries, dependencies, external, total:groups.reduce((n,g)=>n+g.tasks.length,0),
    done:groups.reduce((n,g)=>n+g.done,0)};
}

function initBoard({element,icon,chip,displayCli,card,openNode,showSource,render,
    viewport=document.getElementById("graphViewport"), toolbar=document.getElementById("canvasSummary"),
    turnNumber=null}) {
  let sid, board, prefs = new Map(), camera, pending, lastIssue;
  const storageKey = () => "cli-mesh:groups:" + sid + (turnNumber ? ":turn:" + turnNumber : "");

  function load(detail, included) {
    if (sid !== detail.session.session_id) {
      sid = detail.session.session_id;
      camera = pending = lastIssue = null;
      prefs = new Map();
      try { prefs = new Map(JSON.parse(localStorage.getItem(storageKey()) || "[]")); } catch {}
    }
    board = sessionBoard(detail, included);
  }

  function save() {
    try { localStorage.setItem(storageKey(), JSON.stringify([...prefs].slice(-500))); } catch {}
  }

  function expanded(g) {
    const choice = prefs.get(g.key);
    if (choice && choice.live === Boolean(g.live)) return choice.open;
    return Boolean(turnNumber) || Boolean(g.live) || g === board.defaultGroup;
  }

  function setOpen(g, open) {
    prefs.delete(g.key);
    prefs.set(g.key,{open,live:Boolean(g.live)});
  }

  function reveal(cid, nid) {
    const group = board?.groups.find(g=>g.source.canvas_id===cid &&
      (g.root?.node_id===nid || g.tasks.some(n=>n.node_id===nid)));
    if (group) { pending={cid,nid}; if(!expanded(group)) { setOpen(group,true); save(); } }
  }

  function button(cls, title, action) {
    const el = element("button",cls,title);
    el.type = "button";
    el.onclick = action;
    return el;
  }

  function summary() {
    const {groups,count,entries,dependencies} = board;
    toolbar.replaceChildren();
    if (!turnNumber) toolbar.append(element("strong","","会话画布"));
    toolbar.append(element("span","",groups.length+" 组 · "+count+" 个节点"),
      element("span","edge-key dispatch",entries+" 条派发"),element("span","edge-key",dependencies+" 条依赖"));
    if (board.external) toolbar.append(element("span","","另有 "+board.external+" 条跨轮依赖，见完整任务依赖图"));
    const issues=groups.flatMap(g=>g.issues.map(n=>[g.source.canvas_id,n.node_id]));
    if(issues.length) {
      const next=button("group-issue mesh-next","定位异常 "+issues.length,()=>{
        const i=issues.findIndex(([c,n])=>lastIssue?.[0]===c && lastIssue?.[1]===n);
        lastIssue=issues[(i+1)%issues.length];
        openNode(lastIssue[1],lastIssue[0]);
      });
      next.title="依次查看未解决的异常节点";
      toolbar.append(next);
    }
    if(groups.length) toolbar.append(button("board-action push","展开全部",()=>toggleAll(true)),
      button("board-action","折叠全部",()=>toggleAll(false)));
    if (!turnNumber) toolbar.append(button("board-action","查看原图",()=>showSource(board.defaultGroup?.source.canvas_id)));
  }

  function toggleAll(open) {
    for (const g of board.groups) setOpen(g,open);
    save();
    render();
    camera.fit();
  }

  function timeLabel(g) {
    if (!g.start) return "时间未知";
    const start=new Date(g.start),end=new Date(g.end);
    const format=(d,date)=>d.toLocaleString("zh-CN",{
      ...(date?{month:"2-digit",day:"2-digit"}:{}),hour:"2-digit",minute:"2-digit",hour12:false
    });
    const cross=start.toDateString()!==end.toDateString();
    const first=format(start,cross || start.toDateString()!==new Date().toDateString());
    const last=g.live?"至今":format(end,cross);
    return !g.live&&!cross&&format(start,false)===last ? first : first+" – "+last;
  }

  function place(el,b) {
    Object.assign(el.style,{left:b.x+"px",top:b.y+"px",width:b.width+"px",height:b.height+"px"});
    return el;
  }

  function wires(scene) {
    const make=tag=>document.createElementNS("http://www.w3.org/2000/svg",tag);
    const svg=make("svg");
    svg.setAttribute("class","edges");
    svg.setAttribute("width",scene.width);
    svg.setAttribute("height",scene.height);
    svg.setAttribute("aria-hidden","true");
    for (const link of scene.links) {
      const line=make("path");
      line.setAttribute("d",link.d);
      line.setAttribute("class",link.rail?"mesh-rail":link.dispatch?"edge edge-dispatch":"edge edge-"+link.status);
      svg.append(line);
      if (!link.rail) {
        const tip=make("path");
        tip.setAttribute("d","M"+link.x+" "+link.y+" l-8 -4 v8 Z");
        tip.setAttribute("fill",link.dispatch?"#786ce5":link.status==="running"?"#685bea":"#98adc5");
        svg.append(tip);
      }
    }
    return svg;
  }

  function controller(detail,scene) {
    const owner=place(element("section","board-controller"),scene.owner);
    const name=element("strong","board-owner");
    name.append(icon("box"),displayCli(detail.session.initiator)+" 主控");
    const track=element("div","dispatch-track");
    const fill=element("span");
    fill.style.width=(board.total?board.done/board.total*100:0)+"%";
    track.append(fill);
    const prefix=turnNumber ? "第 "+turnNumber+" 轮 · " : "";
    owner.append(name,element("div","board-meta",prefix+"直接派发 "+board.entries+" 项"),track,
      element("strong","board-done",board.total?board.done+" / "+board.total+" 项已完成":"待派发"));
    return owner;
  }

  function panel(g,surface) {
    const cid=g.source.canvas_id;
    const section=place(element("section","task-group"+(g.open?" expanded":"")+(g.live?" live":"")),g.box);
    section.dataset.canvasId=cid;
    section.dataset.key=g.key;
    if (g.issues.length) section.classList.add("with-issues");
    const head=element("div","group-head");
    g.box.head=head;
    const toggle=button("group-toggle","",()=>{
      const here=head.getBoundingClientRect(), r=surface.getBoundingClientRect();
      setOpen(g,!g.open);
      save();
      render();
      camera.anchor(g.box,{x:here.left-r.left,y:Math.max(12,Math.min(here.top-r.top,r.height-155))});
      g.box.head.querySelector(".group-toggle").focus({preventScroll:true});
    });
    toggle.setAttribute("aria-expanded",String(g.open));
    toggle.dataset.count=g.done+"/"+g.tasks.length;
    toggle.setAttribute("aria-label",(g.open?"折叠":"展开")+g.title+"，完成 "+toggle.dataset.count+"，异常 "+g.issues.length);
    toggle.title=g.tasks.map(t=>displayCli(t.cli)+" · "+(t.label||t.node_id)).join("\n") || g.root?.label || g.title;
    const status=chip(g.status);
    if(g.status==="failed") status.textContent=g.issues.every(n=>window.verifierIssue(n))
      ? (g.issues.every(n=>n.partial_check) ? "部分通过" : "验收异常") : "执行异常";
    if(g.status==="idle") status.textContent="待派发";
    const time=element("span","group-time",timeLabel(g));
    time.title=time.textContent;
    toggle.append(icon("chevron-right"),element("strong","group-name",g.title),time,status);
    const agents=[...new Set(g.tasks.map(t=>displayCli(t.cli)))].join(" · ");
    const actors=element("span","group-agents",agents||"待派发");
    actors.title=agents;
    const meta=element("div","group-info");
    meta.append(actors,element("strong","group-count",g.done+"/"+g.tasks.length));
    if(g.issues.length) meta.append(button("group-issue",g.issues.length+" 个异常",()=>openNode(g.issues[0].node_id,cid)));
    if(g.root) meta.append(button("board-action group-root","主控记录",()=>openNode(g.root.node_id,cid)));
    meta.append(button("board-action group-source","原图",()=>showSource(cid)));
    head.append(toggle,meta);
    section.append(head);
    if(!g.open) {
      const track=element("div","dispatch-track");
      const fill=element("span");
      fill.style.width=(g.tasks.length?g.done/g.tasks.length*100:0)+"%";
      track.append(fill);
      const line=element("div","group-progress");
      line.append(track,element("span","",g.tasks.length?Math.round(100*g.done/g.tasks.length)+"%":"—"));
      section.append(line);
    }
    return section;
  }

  function renderBoard(detail,reset) {
    let previous=reset?null:camera?.state();
    // On a narrow viewport keep labels legible. Full overview is still available.
    if (turnNumber && previous?.overview && previous.w!==viewport.clientWidth) previous=null;
    const surface=element("div","mesh-surface");
    surface.tabIndex=0;
    surface.setAttribute("aria-label","横向会话画布，拖动平移，滚轮缩放，方向键移动，0 全览");
    const world=element("div","mesh-world");
    const scene=meshScene(board.groups,expanded);
    world.style.width=scene.width+"px";
    world.style.height=scene.height+"px";
    world.append(wires(scene),controller(detail,scene));
    const targets=new Map();
    let current, selected;
    for(const g of board.groups) {
      const cid=g.source.canvas_id;
      const box=panel(g,surface);
      world.append(box);
      targets.set(g.box.head.querySelector(".group-toggle"),g.box);
      if(pending?.cid===cid && g.root?.node_id===pending.nid) selected=g.box;
      for(const task of g.tasks) {
        const b=scene.nodes.get(task);
        if(task.status==="running" && (!current || Date.parse(task.started_at||task.created_at)>current.time)) {
          current={g,b,time:Date.parse(task.started_at||task.created_at)};
        }
        if(!b) continue;
        const node=place(card(task,cid),b);
        box.append(node);
        node.style.left=(b.x-g.box.x)+"px";
        node.style.top=(b.y-g.box.y)+"px";
        targets.set(node,b);
        if(pending?.cid===cid && task.node_id===pending.nid) selected=b;
      }
    }
    surface.append(world);
    viewport.replaceChildren(surface);
    viewport.scrollLeft=viewport.scrollTop=0;
    function resume() {
      if(current && !current.b) {
        setOpen(current.g,true);
        save();
        render();
      } else if (current?.b) camera.track(current.b,current.g.box);
      else camera.focus(board.defaultGroup?.box || scene.owner,true);
    }
    camera=meshCamera(surface,world,scene,element,button,previous,resume);
    const first=board.defaultGroup?.box || scene.owner;
    camera.start(!turnNumber && first.x<320 ? first : scene.owner);
    if(selected) camera.focus(selected);
    else if(camera.state().follow && current?.b) camera.track(current.b,current.g.box);
    else if(!previous && turnNumber) {
      if (scene.width*.36<=surface.clientWidth-64 && scene.height*.36<=surface.clientHeight-114) camera.fit();
    } else if(!previous && first.x>320) camera.focus({...first,x:first.x+first.width-298,width:298},true);
    pending=null;
    world.onfocusin=e=>{
      if(!e.target.matches(":focus-visible")) return;
      const r=e.target.getBoundingClientRect(),v=surface.getBoundingClientRect();
      if(r.left<v.left||r.right>v.right||r.top<v.top||r.bottom>v.bottom)
        camera.focus(targets.get(e.target)||targets.get(e.target.closest(".task-group")?.querySelector(".group-toggle"))||scene.owner);
    };
  }
  return {load,summary,reveal,renderBoard};
}
