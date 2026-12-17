"use strict";

// A view over source records. Never rewrite scheduler IDs or edges.
function sessionBoard(detail) {
  const groups = [];
  let count = 0, entries = 0, dependencies = 0;
  for (const source of detail.canvases || []) {
    const view = projectDispatch(source, detail.session.initiator);
    count += source.nodes.length;
    dependencies += view.dependencies;
    entries += view.entries.length;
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
      const active = live && part.tasks.find(n=>n.status===live);
      const latestWork = [...part.tasks].reverse().find(n=>n.cli?.toLowerCase()!=="shell");
      const title = index && part.tasks.length ? (active?.label || latestWork?.label || part.title) : part.title;
      groups.push({...part, title, source, root, live, issues, done, status, stamp, edges,
        entries:view.entries.filter(id=>ids.has(id)), parents:local});
    }
  }
  groups.sort((a,b)=>Number(!!b.live)-Number(!!a.live) || b.stamp-a.stamp || a.key.localeCompare(b.key));
  return {groups, count, entries, dependencies, total:groups.reduce((n,g)=>n+g.tasks.length,0),
    done:groups.reduce((n,g)=>n+g.done,0)};
}

function initBoard({element,icon,chip,displayCli,draw,card,openNode,showSource,render}) {
  const viewport = document.getElementById("graphViewport");
  const toolbar = document.getElementById("canvasSummary");
  let sid, board, prefs = new Map(), scroll = new Map();
  const storageKey = () => "cli-mesh:groups:" + sid;

  function load(detail) {
    if (sid !== detail.session.session_id) {
      sid = detail.session.session_id;
      scroll = new Map();
      prefs = new Map();
      try { prefs = new Map(JSON.parse(localStorage.getItem(storageKey()) || "[]")); } catch {}
    }
    board = sessionBoard(detail);
  }

  function save() {
    try { localStorage.setItem(storageKey(), JSON.stringify([...prefs].slice(-500))); } catch {}
  }

  function expanded(g) {
    const choice = prefs.get(g.key);
    if (choice && choice.live === Boolean(g.live)) return choice.open;
    return Boolean(g.live) || g === board.groups[0];
  }

  function setOpen(g, open) {
    prefs.set(g.key,{open,live:Boolean(g.live)});
  }

  function reveal(cid, nid) {
    const group = board?.groups.find(g=>g.source.canvas_id===cid &&
      (g.root?.node_id===nid || g.tasks.some(n=>n.node_id===nid)));
    if (group) { setOpen(group,true); save(); }
  }

  function button(cls, title, action) {
    const el = element("button",cls,title);
    el.type = "button";
    el.onclick = action;
    return el;
  }

  function summary() {
    const {groups,count,entries,dependencies} = board;
    toolbar.replaceChildren(element("strong","","会话画布"),element("span","",groups.length+" 组 · "+count+" 个节点"),
      element("span","edge-key dispatch",entries+" 条派发"),element("span","edge-key",dependencies+" 条依赖"));
    if (groups.length) {
      const all = button("board-action push","展开全部",()=>toggleAll(true));
      const none = button("board-action","折叠全部",()=>toggleAll(false));
      toolbar.append(all,none);
    }
    toolbar.append(button("board-action","查看原图",()=>showSource(groups[0]?.source.canvas_id)));
  }

  function toggleAll(open) {
    for (const g of board.groups) setOpen(g,open);
    save();
    render();
  }

  function parallel(g,panel) {
    panel.classList.add("parallel");
    for (const task of g.tasks) {
      const slot = element("div","parallel-task");
      const ns = "http://www.w3.org/2000/svg";
      const svg = document.createElementNS(ns, "svg");
      svg.setAttribute("class","edges");
      svg.setAttribute("width","12");
      svg.setAttribute("height","30");
      svg.setAttribute("aria-hidden","true");
      const line = document.createElementNS(ns,"path");
      line.setAttribute("d","M6 0 V25");
      line.setAttribute("class","edge edge-dispatch");
      const tip = document.createElementNS(ns,"path");
      tip.setAttribute("d","M2 22 H10 L6 29 Z");
      tip.setAttribute("fill","#786ce5");
      svg.append(line,tip);
      slot.append(svg,card(task,g.source.canvas_id));
      panel.append(slot);
    }
  }

  function renderBoard(detail, reset) {
    const previousTop = reset ? 0 : viewport.scrollTop;
    const focused = document.activeElement?.closest(".task-group");
    const focusedKey = focused?.dataset.key;
    const focusToggle = document.activeElement?.classList.contains("group-toggle");
    if (!reset) {
      for (const panel of viewport.querySelectorAll(".group-graph")) {
        scroll.set(panel.dataset.key, panel.scrollLeft);
      }
    }
    const {groups,done,total,entries} = board;
    const tree = element("div","session-board");
    const controller = element("section","board-controller");
    const owner = element("div","board-owner");
    owner.append(icon("box"),element("strong","",displayCli(detail.session.initiator)+" 主控"));
    const progress = element("div","dispatch-track");
    const fill = element("span");
    fill.style.width = (total ? done/total*100 : 0)+"%";
    progress.append(fill);
    controller.append(owner,element("span","board-meta","直接派发 "+entries+" 项"),progress,
      element("strong","board-done",total ? done+" / "+total+" 项已完成" : "待派发"));
    tree.append(controller);
    viewport.replaceChildren(tree);
    const nodesToDraw = [];
    for (const g of groups) {
      const cid = g.source.canvas_id;
      const open = expanded(g);
      const row = element("section","task-group"+(open?" expanded":""));
      row.dataset.key = g.key;
      row.dataset.canvasId = cid;
      const head = element("div","group-head");
      const toggle = button("group-toggle","",()=>{
        const before = row.getBoundingClientRect().top;
        setOpen(g,!open);
        save();
        render();
        const next = [...viewport.querySelectorAll(".task-group")].find(el=>el.dataset.key===g.key);
        if (next) {
          viewport.scrollTop += next.getBoundingClientRect().top-before;
          next.querySelector(".group-toggle").focus({preventScroll:true});
        }
      });
      toggle.setAttribute("aria-expanded",String(open));
      const name = element("strong","group-name",g.title || "任务组");
      name.title = name.textContent;
      const status = chip(g.status);
      if (g.status==="failed") status.textContent = "执行异常";
      if (g.status==="idle") status.textContent = "待派发";
      toggle.append(icon("chevron-right"),name);
      if (g.entries.length > 1 && g.entries.length === g.tasks.length) {
        toggle.append(element("span","group-parallel",g.tasks.length+" 项可并行"));
      }
      toggle.append(element("span","group-count",g.done+"/"+g.tasks.length),status);
      head.append(toggle);
      if (g.issues.length) {
        const issue = button("group-issue",g.issues.length+" 个异常",()=>openNode(g.issues[0].node_id,cid));
        issue.title = "查看首个异常 · "+g.issues[0].label;
        head.append(issue);
      }
      if (g.root) {
        const link = button("board-action group-root","主控记录",()=>openNode(g.root.node_id,cid));
        link.dataset.nodeId = g.root.node_id;
        head.append(link);
      }
      const source = button("board-action group-source","原图",()=>showSource(cid));
      source.title = "查看完整依赖图 · "+g.source.name;
      head.append(source);
      row.append(head);
      tree.append(row);
      if (!open) continue;
      for (const [parent,task] of g.edges) {
        const line = element("div","group-upstream");
        const parentLink = button("board-action",parent.label || parent.node_id,()=>openNode(parent.node_id,cid));
        parentLink.title = parentLink.textContent;
        line.append(element("span","","上游"),parentLink,element("span","","→ "+(task.label || task.node_id)));
        row.append(line);
      }
      if (g.tasks.length) {
        const panel = element("div","group-graph");
        panel.dataset.key = g.key;
        row.append(panel);
        nodesToDraw.push([g,panel]);
      }
    }
    for (const [g,panel] of nodesToDraw) {
      if (g.entries.length === g.tasks.length && g.tasks.length > 1) {
        parallel(g,panel);
        continue;
      }
      draw(g.source,g,panel);
      const active = panel.querySelector(".node-card.running,.node-card.review,.node-card.queued");
      panel.scrollLeft = scroll.get(g.key) ?? (active ? active.offsetLeft+active.offsetWidth-panel.clientWidth+18 : 0);
    }
    viewport.scrollTop = previousTop;
    if (focusedKey && focusToggle) {
      const row = [...tree.querySelectorAll(".task-group")].find(el=>el.dataset.key===focusedKey);
      row?.querySelector(".group-toggle").focus({preventScroll:true});
    }
  }
  return {load,summary,reveal,renderBoard};
}
