"use strict";

// Native roots share a timestamp with the prompt. Other dispatches have only
// a creation time in Mesh, so show the basis of that association explicitly.
function turnTasks(turns, canvases, project) {
  const groups = turns.map(() => []);
  const unassigned = [];
  const times = turns.map(t => Date.parse(t.started_at));
  for (const canvas of canvases) {
    const {root, tasks} = project(canvas);
    const native = root && /^turn_\d+$/.test(canvas.canvas_id);
    const rootTime = Date.parse(root?.created_at);
    const seq = Number(canvas.canvas_id.slice(5)) - 1;
    const exact = native ? (times[seq] === rootTime ? seq : times.indexOf(rootTime)) : -1;
    for (const node of tasks) {
      const at = Date.parse(node.created_at);
      const index = exact >= 0 ? exact : times.findLastIndex(time => time <= at);
      const item = {node, cid:canvas.canvas_id, byTime:exact < 0};
      (groups[index] || unassigned).push(item);
    }
  }
  return {groups, unassigned};
}

function initTurns(boardOptions, formatDuration) {
  const {element:el, displayCli, chip, openNode, icon} = boardOptions;
  const host = document.getElementById("graphViewport");
  const number = n => n == null ? "—" : n.toLocaleString("zh-CN");
  const percent = row => row.input_tokens && row.cached_tokens != null
    ? (100 * row.cached_tokens / row.input_tokens).toFixed(1) + "%" : "—";
  const time = value => Number.isFinite(Date.parse(value)) ? new Date(value).toLocaleTimeString("zh-CN",{hour12:false}) : "—";
  function button(cls, text, action) {
    const b = el("button", cls, text);
    b.type = "button";
    b.onclick = action;
    return b;
  }
  function breakdown(row) {
    const bar = el("span","turn-bar");
    bar.setAttribute("aria-hidden","true");
    if (!row?.total_tokens || row.cached_tokens == null) return bar;
    for (const [value, color] of [[row.cached_tokens,"green"], [row.input_tokens-row.cached_tokens,"accent"], [row.output_tokens,"amber"]]) {
      const part = el("span");
      part.style.flex = String(Math.max(value,0));
      part.style.background = "var(--"+color+")";
      bar.append(part);
    }
    return bar;
  }
  function totals(timeline) {
    const row = timeline.usage;
    const panel = el("section","turn-totals");
    const metrics = [["主控累计 Token",row?.total_tokens],["缓存读取",row?.cached_tokens],
      ["未缓存输入",row?.cached_tokens != null ? row.input_tokens-row.cached_tokens : null],
      ["输出",row?.output_tokens]];
    for (const [label, value] of metrics) {
      const cell = el("div");
      cell.append(el("span","",label), el("strong","",number(value)));
      panel.append(cell);
    }
    panel.append(breakdown(row));
    if (timeline.unassigned_tokens) panel.append(el("small","",number(timeline.unassigned_tokens)+" Token 无法归入具体轮次，已计入总量"));
    return panel;
  }
  function requests(turn) {
    const box = el("section","turn-detail");
    const rows = turn.requests;
    const snapshot = rows[0]?.snapshot;
    box.append(el("h3","","第 "+turn.number+" 轮 · "+(snapshot ? "累计读数差值" : "请求明细")
      +"（"+rows.length+"）"));
    box.append(el("div","turn-prompt",turn.summary));
    if (!rows.length) {
      box.append(el("p","","这一轮暂无可核实的用量记录。"));
      return box;
    }
    const wrap = el("div","turn-table");
    const table = el("table");
    const head = el("tr");
    for (const label of ["序号","记录时间","模型","输入（含缓存）","缓存读取","缓存命中率","输出","总 Token"]) head.append(el("th","",label));
    const thead = el("thead");
    thead.append(head);
    const body = el("tbody");
    rows.forEach((row,i)=>{
      const tr = el("tr");
      for (const v of [i+1,time(row.at),row.model || "—",number(row.input_tokens),number(row.cached_tokens),
        percent(row),number(row.output_tokens),number(row.total_tokens)]) tr.append(el("td","",v));
      body.append(tr);
    });
    table.append(thead,body);
    wrap.append(table);
    box.append(wrap);
    return box;
  }
  function taskButton({node,cid,byTime}) {
    const b = button("turn-child","",()=>openNode(node.node_id,cid));
    const name = displayCli(node.cli);
    b.append(el("b","",name),el("span","",node.label || node.node_id),chip(node.status));
    b.title = (node.label || node.node_id) + (byTime ? " · 按任务创建时间归组" : " · 原生派发记录");
    return b;
  }
  function createFlow(turnNumber) {
    const viewport = el("div","turn-flow");
    const toolbar = el("div","turn-toolbar");
    let source;
    const board = initBoard({...boardOptions, viewport, toolbar, turnNumber,
      render:()=>board.renderBoard(source, false)});
    return {turnNumber, board, show(panel, detail, items, pending) {
      source = detail;
      panel.append(toolbar, viewport);
      board.load(detail, new Set(items.map(item=>item.node)));
      if (pending) board.reveal(pending.cid,pending.nid);
      board.summary();
      const headerHeight=toolbar.offsetHeight+panel.firstElementChild.offsetHeight;
      viewport.style.height=Math.min(740,Math.max(290,host.clientHeight-headerHeight-32))+"px";
      board.renderBoard(detail,false);
    }};
  }

  function disclosure(items) {
    const line = el("span","turn-disclosure");
    const failed = items.filter(({node})=>["failed","blocked"].includes(node.status) && !node.resolution?.resolved).length;
    const live = items.filter(({node})=>["running","queued","review"].includes(node.status)).length;
    const done = items.filter(({node})=>node.status==="done").length;
    line.append(el("span","",done+"/"+items.length+" 已完成"));
    if (live) line.append(el("span","turn-live",live+" 进行中"));
    if (failed) line.append(el("span","turn-issues",failed+" 异常"));
    line.append(el("b","turn-action","展开流程"),icon("chevron-right"));
    return line;
  }

  let sid, selected, flow, pending, mode;
  function reveal(cid,nid) { pending = {cid,nid}; }

  function render(detail) {
    const {turns} = detail.timeline;
    const isNew = sid !== detail.session.session_id;
    if (isNew) {sid=detail.session.session_id; selected=flow=null;}
    const previous = host.querySelector(".turn-strip");
    const left = previous?.scrollLeft || 0, top = host.scrollTop;
    const oldTable = host.querySelector(".turn-table");
    const tableTop = oldTable?.scrollTop, tableLeft = oldTable?.scrollLeft;
    const follow = !previous || previous.scrollWidth - left - previous.clientWidth < 5;
    const {groups, unassigned} = turnTasks(turns,detail.canvases,c=>projectDispatch(c,detail.session.initiator));
    const target = !pending ? -1 : groups.findIndex(items=>items.some(({cid,node})=>
      cid===pending.cid && node.node_id===pending.nid));
    const navigate = target >= 0 && (target!==selected || mode!=="flow");
    const flowVisible = previous && host.querySelector(".turn-flow") &&
      previous.getBoundingClientRect().bottom <= host.getBoundingClientRect().top+40;
    if (target >= 0) {selected=target; mode="flow";}
    const wrap = el("div","turn-canvas");
    const header = el("div","turn-heading");
    header.append(el("strong","","对话轮次"),el("span","",turns.length+" 轮 · 选择轮次查看流程或请求明细"));
    const strip = el("div","turn-strip");
    function go(index) {
      const card = strip.children[index];
      if (card) strip.scrollTo({left:card.offsetLeft-16,behavior:"smooth"});
    }
    const first = button("board-action push","首轮",()=>go(0));
    const last = button("board-action","最新一轮",()=>go(turns.length-1));
    header.append(first,last);
    const panel = el("div","turn-expanded");
    panel.id = "turnExpanded";
    function select(index, view) {
      selected = index;
      mode = view;
      [...strip.querySelectorAll(".turn-card")].forEach((b,i)=>{
        b.setAttribute("aria-expanded",String(i===index));
        const action=b.querySelector(".turn-action");
        if (action) action.textContent=i===index ? "收起" : "展开流程";
      });
      panel.replaceChildren();
      const turn=turns[index];
      if (!turn) {flow=null;return;}
      const items=groups[index];
      const nav=el("div","turn-nav");
      const title=el("strong","","第 "+turn.number+" 轮");
      title.title=turn.summary;
      nav.append(title);
      function tab(label, name) {
        const control=button("board-action",label,()=>select(index,name));
        control.setAttribute("aria-pressed",String(mode===name));
        nav.append(control);
      }
      if (items.length) {
        tab("任务流程 ("+items.length+")","flow");
        tab("请求明细 ("+turn.requests.length+")","requests");
        const summary=el("span","turn-nav-summary",turn.summary);
        summary.title=turn.summary;
        nav.append(summary);
        if (turn.total_tokens) nav.append(el("span","turn-nav-amount","主控 "+number(turn.total_tokens)+" Token"));
      }
      nav.append(button("board-action push","收起",()=>{
        select(null);
        strip.children[index].querySelector(".turn-card").focus({preventScroll:true});
        strip.scrollIntoView({block:"nearest"});
      }));
      panel.append(nav);
      if (mode==="flow" && items.length) {
        if (flow?.turnNumber!==turn.number) flow=createFlow(turn.number);
        flow.show(panel,detail,items,pending);
      } else panel.append(requests(turn));
    }
    function showPanel() {
      const space=host.getBoundingClientRect();
      const pos=panel.getBoundingClientRect();
      const distance=Math.min(pos.top-space.top-10, pos.bottom-space.bottom+12);
      if (distance>0 || pos.top < space.top) host.scrollTop += distance;
    }
    turns.forEach((t,i)=>{
      const col = el("div","turn-column");
      const card = button("turn-card","",()=>{
        if (selected===i) select(null);
        else {
          select(i,groups[i].length ? "flow" : "requests");
          showPanel();
        }
      });
      card.setAttribute("aria-controls",panel.id);
      const line = el("span","turn-line");
      const stamp = el("span","",time(t.started_at));
      stamp.title = new Date(t.started_at).toLocaleString("zh-CN");
      line.append(el("b","","第 "+t.number+" 轮"),stamp);
      const summary = el("strong","turn-question",t.summary);
      summary.title = t.summary;
      const model = el("span","turn-model",t.model || "模型待记录");
      model.title = model.textContent;
      const amount = el("span","turn-amount",t.total_tokens ? number(t.total_tokens) : "暂未实报");
      if (t.total_tokens) amount.append(el("small",""," Token"));
      const stats = el("span","turn-line");
      const duration = el("span","",(t.ended_at && detail.session.initiator==="Codex" ? "" : "约 ")+formatDuration(t.duration_sec));
      if (t.duration_sec == null) duration.textContent="耗时未知";
      duration.title="从提问到结束或最近一条用量记录的时长";
      const cache = el("span","","命中 "+percent(t));
      cache.title="本轮缓存读取 ÷ 本轮总输入";
      stats.append(cache,duration,el("span","",t.requests.length+(t.requests[0]?.snapshot ? " 次增量" : " 次请求")));
      card.append(line,summary,model,amount,breakdown(t),stats);
      if (groups[i].length) card.append(disclosure(groups[i]));
      col.append(card);
      strip.append(col);
    });
    wrap.append(totals(detail.timeline),header,strip,panel);
    if (unassigned.length) {
      wrap.append(el("div","turn-heading","未关联轮次的任务"));
      for (const item of unassigned) wrap.append(taskButton(item));
    }
    if (detail.canvases.length) wrap.append(el("div","turn-note","主控用量不含派发任务。无原生轮次标识的任务按创建时间归组。"));
    host.replaceChildren(wrap);
    select(selected,mode);
    pending=null;
    if (previous && !isNew && oldTable) {
      const table = panel.querySelector(".turn-table");
      if (table) {table.scrollTop=tableTop; table.scrollLeft=tableLeft;}
    }
    strip.scrollLeft = isNew || follow ? strip.scrollWidth : left;
    host.scrollTop = isNew || !previous ? 0 : top;
    if (navigate) go(target);
    if (navigate || (flowVisible && !isNew && mode==="flow")) showPanel();
  }
  return {render,reveal};
}

if (typeof module !== "undefined") module.exports = turnTasks;
