"use strict";
window.initContext = function ({api, copyText}) {
  const byId = id => document.getElementById(id);
  const strip = byId("contextStrip"), dialog = byId("contextDialog"), digest = byId("digestDialog");
  const advice = ["可继续使用", "留意上下文", "建议准备交接", "建议阶段结束后换对话"];
  const modes = {new:"新建", reused:"复用", rotated:"换新"};
  const THROTTLE = 8000;
  let session, data, sequence = 0, last = 0, digestSeq = 0, timer = 0;
  const route = name => "/api/sessions/" + encodeURIComponent(session.session_id) + "/" + name;
  const tokens = n => n >= 1000 ? (Math.round(n/100)/10) + "K" : String(n);
  const pct = row => Math.round(100 * row.used / row.limit) + "%";
  const when = at => at && Number.isFinite(Date.parse(at)) ? new Date(at).toLocaleString() : "";
  const known = n => typeof n === "number" && Number.isFinite(n);
  const showTokens = n => known(n) ? tokens(n) : "未知";
  const turnLabel = lane => (known(lane.turn) ? lane.turn : "未知") + "/" +
    (known(lane.max_turns) ? lane.max_turns : "未知");
  const reusesText = lane => known(lane.reuses) ? lane.reuses + " 次" : "未知";
  function put(parent, tag, value, cls) {
    const el = document.createElement(tag);
    if (value != null) el.textContent = value;
    if (cls) el.className = cls;
    parent.appendChild(el);
    return el;
  }
  function bar(parent, row) {
    const track = put(parent,"span",null,"ctx-track");
    track.dataset.level = row.level;
    track.setAttribute("aria-hidden","true");
    put(track,"span",null,"ctx-fill").style.width = Math.min(100, 100 * row.used / row.limit) + "%";
  }
  function note(parent, row) {
    if (row.limit) put(parent,"span",advice[row.level],"ctx-note").dataset.level = row.level;
  }
  function laneStatus(lane) {
    if (lane.running) return "执行中";
    if (lane.rotate) return "下次换新";
    const turn = known(lane.turn) ? lane.turn : null;
    const maxTurns = known(lane.max_turns) ? lane.max_turns : null;
    const context = known(lane.context) ? lane.context : null;
    const maxTokens = known(lane.max_tokens) ? lane.max_tokens : null;
    if ((turn !== null && maxTurns !== null && turn + 1 >= maxTurns) ||
        (context !== null && maxTokens !== null && context >= maxTokens * .85)) return "即将换新";
    return modes[lane.mode] || "";
  }
  function render() {
    const row = data.controller;
    const ds = Array.isArray(data.deepseek) ? data.deepseek : [];
    const lanes = Array.isArray(data.kimi) ? data.kimi : [];
    strip.replaceChildren();
    const main = put(strip,"span",null,"ctx-part");
    put(main,"b",(session.initiator === "Antigravity" ? "AGY" : session.initiator || "主控") + " 上下文");
    if (row?.limit) {
      bar(main,row);
      put(main,"b","约 " + pct(row));
      put(main,"span",tokens(row.used) + " / " + tokens(row.limit));
      note(main,row);
    } else {
      put(main,"span",row ? "约 " + tokens(row.used) + " · 上限未知" : "暂无读数");
    }
    if (Array.isArray(data.deepseek)) {
      const part = put(strip,"span",null,"ctx-part");
      put(part,"b","DeepSeek");
      if (ds.length) {
        const running = ds.filter(l => l.running).length;
        const rotate = ds.filter(l => !l.running && l.rotate).length;
        const reused = ds.reduce((n,l) => n + (l.reuses || 0),0);
        const parts = [ds.length + " 个会话"];
        if (running) parts.push(running + " 执行中");
        parts.push((ds.length-running-rotate) + " 空闲");
        if (rotate) parts.push(rotate + " 待换新");
        parts.push("已复用 " + reused + " 次");
        put(part,"span",parts.join(" · ")).title = "当前工作线的会话与已完成的复用次数，历史用量见「Token 用量」";
      } else if (!session.outsidePool) put(part,"span","暂无可复用会话");
      if (session.outsidePool) put(part,"span",(ds.length ? "另有 " : "") + session.outsidePool + " 个独立任务执行中");
    }
    const kimiPart = put(strip,"span",null,"ctx-part");
    const lane = lanes[0];
    put(kimiPart,"b","Kimi");
    if (lane) {
      put(kimiPart,"span",lane.lane + " · " + lane.turn + "/" + lane.max_turns + " 轮 · " + laneStatus(lane));
      if (lanes.length > 1) put(kimiPart,"span","共 " + lanes.length + " 条工作线");
    } else put(kimiPart,"span","暂无复用记录");
    put(strip,"span",row?.editable && !row.limit ? "设置 AGY 上限 ›" : "查看详情 ›","ctx-link");
    strip.hidden = false;
  }
  function reference(host,row) {
    const form = put(host,"form");
    const label = put(form,"label","AGY 窗口上限");
    label.htmlFor = "contextLimit";
    const field = put(form,"input");
    Object.assign(field,{id:"contextLimit",type:"number",min:"1",max:"100000",step:"0.001",
                         required:true,value:row.limit ? row.limit / 1000 : "",placeholder:"如 512"});
    put(form,"span","K");
    const save = put(form,"button","保存","button");
    save.type = "submit";
    if (row.limit) {
      const clear = put(form,"button","清除","button");
      clear.type = "button";
      clear.onclick = () => submit(null);
    }
    const hint = put(host,"p","按 AGY 的 Context Window 填写，仅用于本对话的当前模型。不会更改模型设置。");
    form.onsubmit = e => { e.preventDefault(); void submit(Math.round(field.valueAsNumber * 1000)); };
    async function submit(limit) {
      const seq = ++sequence;
      Array.from(form.elements).forEach(el => el.disabled = true);
      try {
        const updated = await api(route("context"), {method:"POST",headers:{"X-CLI-Mesh-Review":"1"},
          body:JSON.stringify({model:row.model,limit})});
        if (seq !== sequence) return;
        data = updated;
        render();
        details();
      } catch (e) { hint.textContent = e.message; }
      finally { Array.from(form.elements).forEach(el => el.disabled = false); }
    }
  }
  function details() {
    const host = byId("contextContent");
    host.replaceChildren();
    byId("contextSession").textContent = session.title;
    const main = put(host,"section");
    const row = data.controller;
    put(main,"h3","主控上下文");
    if (!row) put(main,"p","缺少可核实的本地计量记录，无法估算当前占用。");
    else {
      const values = put(main,"div",null,"ctx-values");
      put(values,"strong","约 " + tokens(row.used) + (row.limit ? " / " + tokens(row.limit) + " · " + pct(row) : " · 上限未知"));
      note(values,row);
      if (row.limit) {
        bar(main,row);
        put(main,"div","剩余约 " + tokens(Math.max(0,row.limit-row.used)) + " · " +
          (row.limit_source === "native" ? "上限来自客户端记录" : "上限来自本地设置"));
      }
      put(main,"p",[row.model, when(row.at)].filter(Boolean).join(" · "));
      put(main,"p","最近输入 " + tokens(row.input) + "（含缓存） + 输出 " + tokens(row.output) + "。按单次调用估算，以客户端显示为准。");
      if (row.trend.length > 1) put(main,"p","最近 " + row.trend.length + " 次 · " + row.trend.map(tokens).join(" → "));
      if (row.editable) reference(main,row);
      put(main,"p","从 50% 起提醒留意，70% 建议准备交接，85% 建议阶段结束后换对话。不会自动切换主控。");
    }
    if (Array.isArray(data.deepseek)) {
      const dsBox = put(host,"section");
      put(dsBox,"h3","DeepSeek 会话复用");
      if (session.outsidePool) put(dsBox,"p",session.outsidePool + " 个任务正在独立执行，未计入下方的可复用会话。");
      if (!data.deepseek.length) put(dsBox,"p","暂无可核实的复用记录。");
      data.deepseek.forEach(lane => {
        const item = put(dsBox,"div",null,"ctx-lane");
        const head = put(item,"div",null,"ctx-values");
        put(head,"b",[lane.lane,lane.directory].filter(Boolean).join(" · ") || "未命名工作线");
        put(head,"span",lane.running ? "执行中" : lane.rotate ? "下次换新" : "空闲","ctx-link");
        put(item,"p",[lane.task || "任务未知",when(lane.at)].filter(Boolean).join(" · "));
        put(item,"p","第 " + turnLabel(lane) + " 轮 · 已复用 " + reusesText(lane) + (lane.mode === "rotated" ? " · 已换新" : ""));
        put(item,"p","最近上下文约 " + showTokens(lane.context) + " · 换新阈值 " + showTokens(lane.max_tokens) +
          " · 累计实报 " + (known(lane.total_tokens) ? lane.total_tokens.toLocaleString("zh-CN") : "未知") + " Token");
      });
      if (data.deepseek.length) put(dsBox,"p","并行任务优先使用空闲会话，不够时新开。轮次或最近上下文达到阈值后，下轮换新。");
    }
    const box = put(host,"section");
    put(box,"h3","Kimi 会话复用");
    const kimiLanes = Array.isArray(data.kimi) ? data.kimi : [];
    if (!kimiLanes.length) put(box,"p","暂无可核实的复用记录。旧版任务和独立任务不计入工作线。");
    kimiLanes.forEach(lane => {
      const item = put(box,"div",null,"ctx-lane");
      const head = put(item,"div",null,"ctx-values");
      put(head,"b",[lane.lane,lane.directory].filter(Boolean).join(" · "));
      put(head,"span",laneStatus(lane),"ctx-link");
      put(item,"p",[lane.task,when(lane.at)].filter(Boolean).join(" · "));
      put(item,"p",lane.turn + "/" + lane.max_turns + " 轮 · " +
        (lane.context ? "最近上下文 " + tokens(lane.context) : "暂无上下文读数") +
        " · 换新阈值 " + tokens(lane.max_tokens));
    });
    if (kimiLanes.length) put(box,"p","达到轮数或上下文阈值后，下次派活会携带近期摘要换新。并行任务可使用不同工作线。");
    const footer = put(host,"section",null,"ctx-values");
    put(footer,"span","按阶段整理画布可保留主会话。");
    put(footer,"button","生成交接摘要","button").onclick = openDigest;
    if (!dialog.open) dialog.showModal();
  }
  strip.onclick = () => data ? details() : load(session,true);
  byId("closeContext").onclick = () => dialog.close();
  function reset() {
    ++sequence;
    ++digestSeq;
    clearTimer();
    session = data = null;
    last = 0;
    strip.hidden = byId("digestButton").disabled = true;
    dialog.close();
    digest.close();
  }
  function clearTimer() {
    if (timer) window.clearTimeout(timer);
    timer = 0;
  }
  function schedule(delay) {
    if (timer || !session) return;
    timer = window.setTimeout(() => {
      timer = 0;
      if (!document.hidden) void load(session, true);
    }, Math.max(0, delay));
  }
  async function load(next, force=false) {
    if (!next?.session_id) return;
    if (session?.session_id !== next.session_id) reset();
    session = next;
    byId("digestButton").disabled = false;
    if (dialog.open) return;
    if (!force) {
      const wait = THROTTLE - (Date.now() - last);
      if (wait > 0) { schedule(wait); return; }
    }
    clearTimer();
    last = Date.now();
    const seq = ++sequence;
    try {
      const result = await api(route("context"));
      if (seq !== sequence) return;
      data = result;
      render();
    } catch (e) {
      if (seq !== sequence) return;
      data = null;
      strip.hidden = false;
      strip.textContent = "上下文读取失败，点击重试";
    }
  }
  window.setInterval(() => { if (!document.hidden) void load(session); }, 15000);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) void load(session,true); });
  dialog.onclose = () => { if (session) void load(session,true); };
  const field = byId("digestText"), feedback = byId("digestFeedback");
  const copy = byId("copyDigest"), download = byId("downloadDigest");
  async function openDigest() {
    if (!session) return;
    const seq = ++digestSeq;
    dialog.close();
    byId("digestSession").textContent = session.title + " · 全部画布";
    copy.disabled = download.disabled = field.disabled = true;
    field.value = "";
    feedback.textContent = "正在本地整理任务记录…";
    digest.showModal();
    try {
      const result = await api(route("digest"));
      if (seq !== digestSeq || !digest.open) return;
      field.value = result.text;
      copy.disabled = download.disabled = field.disabled = false;
      feedback.textContent = "仅整理本地任务记录。可补充对话中的决定，核对后复制到新会话。关闭后不保存编辑。";
    } catch (e) { if (seq === digestSeq) feedback.textContent = e.message; }
  }
  byId("digestButton").onclick = openDigest;
  byId("closeDigest").onclick = () => digest.close();
  copy.onclick = async () => {
    try { await copyText(field.value); feedback.textContent = "已复制，可粘贴到新会话。"; }
    catch { field.select(); feedback.textContent = "请使用系统复制快捷键。"; }
  };
  download.onclick = () => {
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([field.value],{type:"text/markdown;charset=utf-8"}));
    a.download = "CLI-Mesh-交接摘要.md";
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href),1000);
  };
  return {load, reset};
};
