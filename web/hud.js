"use strict";
(() => {
  const $ = (s) => document.querySelector(s);
  const $$ = (s) => Array.from(document.querySelectorAll(s));
  const hud = $("#hud"),
    home = $("#home"),
    rail = $("#rail"),
    titles = $("#titles"),
    panels = $("#panels"),
    connection = $("#connection");
  const bridge = window.webkit?.messageHandlers?.mesh;
  const native = Boolean(bridge && new URLSearchParams(location.search).get("native") === "1");
  const reduced = matchMedia("(prefers-reduced-motion: reduce)");
  const palette = ["#93efff", "#d5bcff", "#ffcb87", "#aae6bd", "#ffbfd8", "#9fbeff", "#c7de8c", "#d9dcff"];
  const agents = {
    codex: "Codex",
    agy: "AGY",
    deepseek: "DeepSeek",
    kimi: "Kimi",
    claude: "Claude",
    shell: "Shell",
    gemini: "Gemini",
    qwen: "Qwen",
    mesh: "Mesh",
  };
  const esc = (v) =>
    String(v ?? "").replace(
      /[&<>"']/g,
      (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c],
    );
  const svg = (key) => '<svg class="icon" aria-hidden="true"><use href="#' + key + '"/></svg>';
  const logo = (agent) =>
    agent === "mesh"
      ? '<img class="logo mesh" src="/hud-icon.png" alt="">'
      : '<svg class="logo ' + agent + '" aria-hidden="true"><use href="#brand-' + agent + '"/></svg>';
  const iconMap = {
    wait: "clock",
    verify: "alert",
    error: "alert",
    done: "check",
    queue: "queue",
    passed: "right",
    unknown: "unknown",
    stop: "dismiss",
  };
  const label = (s) => MeshHUD.labels[s] || "状态未知";
  const mark = (s) =>
    iconMap[s]
      ? svg(iconMap[s])
      : s === "run" || s === "merge"
        ? '<span class="wave"><b></b><b></b><b></b><b></b></span>'
        : "";
  const status = (s) => '<span class="status" data-state="' + s + '">' + mark(s) + label(s) + "</span>";
  const cl = (x, l, h) => Math.max(l, Math.min(h, x));
  const post = (message) => {
    if (native) bridge.postMessage(message);
  };
  const byId = (id) => groups.find((g) => g.id === id);
  const childOf = (g, id) => g?.children.find((c) => c.id === id);
  const button = (id) => $$(".agent").find((b) => b.dataset.id === id);
  const indexOf = (key) => assignments.get(key);
  function load(key, fallback) {
    try {
      return JSON.parse(localStorage.getItem("mesh.hud." + key)) ?? fallback;
    } catch {
      return fallback;
    }
  }
  function save(key, value) {
    try {
      localStorage.setItem("mesh.hud." + key, JSON.stringify(value));
    } catch {}
  }
  const assignments = new Map(load("serials", []));
  const pins = new Set(load("pins", [])),
    folded = new Set();
  let anchor = load("anchor", null),
    groups = [],
    selection = { shown: [], more: [], all: [] };
  let mode = "rest",
    focus = "",
    task = "",
    lastSnapshot = null,
    lastAt = 0,
    offline = false;
  let hoverTimer,
    leaveTimer,
    noticeTimer,
    frameKey = "",
    showKey = "",
    viewKey = "",
    drag,
    dragged = false;
  let pending = [],
    activeFlights = [],
    buffered = null,
    quietUntil = 0;
  const busyMotion = () => activeFlights.length || pending.length;
  const holding = () => new Set([...activeFlights, ...pending].flatMap((e) => [e.from, e.to]));
  function identity(g) {
    if (!assignments.has(g.id)) {
      const used = new Set(
        Array.from(assignments.values())
          .filter((a) => a.agent === g.agent)
          .map((a) => a.no),
      );
      let no = 1;
      while (used.has(no)) no++;
      assignments.set(g.id, { no, agent: g.agent, tint: palette[assignments.size % palette.length] });
      save("serials", Array.from(assignments));
    }
    return indexOf(g.id);
  }
  function who(g) {
    const { no, tint } = identity(g);
    return '<span class="who" style="--idcolor:' + tint + '">' + agents[g.agent] + "<i>" + no + "</i></span>";
  }
  function shortName(g) {
    return g.project && g.project !== "未命名对话" ? g.project : "会话 · " + g.id.slice(-6);
  }
  function letter(g, c) {
    const siblings = g.children.filter((a) => a.agent === c.agent);
    const n = siblings.indexOf(c);
    return siblings.length < 2 ? "" : n < 26 ? String.fromCharCode(n + 65) : String(n + 1);
  }
  const taskName = (g, c) => agents[c.agent] + (letter(g, c) ? " " + letter(g, c) : "");
  function agentButton(g, a) {
    const parent = g === a,
      id = identity(g),
      s = offline ? "unknown" : a.state;
    const flag = offline ? "unknown" : parent ? MeshHUD.flag(g, Date.now()) || s : s;
    const tag = parent
      ? '<span class="serial">' + id.no + "</span>"
      : letter(g, a)
        ? '<span class="letterID">' + letter(g, a) + "</span>"
        : "";
    const badge = iconMap[flag]
      ? '<span class="badge" data-state="' + flag + '">' + mark(flag) + "</span>"
      : "";
    const pin = parent && pins.has(g.id) ? '<span class="pinned">' + svg("pin") + "</span>" : "";
    const title = parent
      ? agents[g.agent] + " " + id.no + " · " + shortName(g) + "，右键查看选项"
      : taskName(g, a) + " · " + a.job;
    return (
      '<button class="agent ' +
      (parent ? "parent" : "child") +
      '" data-id="' +
      esc(a.id) +
      '" data-state="' +
      s +
      '" data-agent="' +
      a.agent +
      '" aria-label="' +
      esc(title) +
      "，" +
      label(flag) +
      '"><span class="orbit">' +
      logo(a.agent) +
      '<span class="spark"></span>' +
      tag +
      badge +
      pin +
      "</span></button>"
    );
  }
  function branch(g, held) {
    const kids = MeshHUD.leaves(g, Date.now(), held);
    const collapse = folded.has(g.id) && kids.visible.length;
    const children = collapse ? [] : kids.visible;
    const n = children.length;
    const path =
      "M16 48 Q9 51 9 59 V" +
      (73 + (n - 1) * 46) +
      " " +
      children.map((c, i) => "M9 " + (73 + i * 46) + " q0 8 8 8 h4").join(" ");
    const trunk = n
      ? '<svg class="trunk" aria-hidden="true" viewBox="0 0 62 ' +
        (58 + n * 46) +
        '"><path class="line" d="' +
        path +
        '"/></svg>'
      : "";
    const extra =
      kids.extra && !collapse
        ? '<button class="childMore" data-detail="' +
          esc(g.id) +
          '" aria-label="查看所有子代理">+' +
          kids.extra +
          "</button>"
        : "";
    return (
      '<section class="tree ' +
      (collapse ? "folded" : "") +
      '" data-group="' +
      esc(g.id) +
      '" style="--idcolor:' +
      identity(g).tint +
      '">' +
      trunk +
      agentButton(g, g) +
      '<div class="children">' +
      children.map((c) => agentButton(g, c)).join("") +
      extra +
      "</div></section>"
    );
  }
  function nameTag(g) {
    const s = offline ? "unknown" : MeshHUD.flag(g, Date.now()) || g.state;
    const text =
      s === "run" || s === "done" ? "" : s === "error" && g.state === "run" ? "子任务异常" : label(s);
    return (
      '<button class="nameTag glass" data-detail="' +
      esc(g.id) +
      '" data-state="' +
      s +
      '">' +
      who(g) +
      '<span class="shortName">' +
      esc(shortName(g)) +
      '</span><span class="signal">' +
      mark(s) +
      text +
      "</span>" +
      (pins.has(g.id) ? svg("pin") : "") +
      "</button>"
    );
  }
  function action(key, text, icon, kind = "source") {
    return (
      '<button class="' + kind + '" data-action="' + key + '">' + (icon ? svg(icon) : "") + text + "</button>"
    );
  }
  const close = '<button class="x" aria-label="关闭" data-action="close">' + svg("x") + "</button>";
  function sessionRow(g) {
    const name = shortName(g);
    return (
      '<button class="sessionRow" data-detail="' +
      esc(g.id) +
      '">' +
      logo(g.agent) +
      who(g) +
      status(offline ? "unknown" : MeshHUD.flag(g, Date.now()) || g.state) +
      '<span class="shortName" title="' +
      esc(name) +
      '">' +
      (pins.has(g.id) ? "已固定 · " : "") +
      esc(name) +
      "</span></button>"
    );
  }
  function summary() {
    const more = mode === "more",
      all = more ? selection.more : selection.all;
    const head =
      '<div class="head"><div class="identity">' +
      logo("mesh") +
      (more ? "其他主控" : "CLI Mesh") +
      "</div>" +
      close +
      "</div>";
    const tip = offline
      ? "连接中断，正在重连"
      : all.length
        ? all.length + " 个主控对话 · 点击查看详情"
        : "等待新对话";
    const foot =
      '<div class="foot">' +
      action("side", hud.classList.contains("left") ? "靠右停放" : "靠左停放", "stack") +
      action("web", "网页画布", "open", "link") +
      (native ? action("quit", "退出", "exit") : "") +
      "</div>";
    return (
      head +
      foot +
      "<h3>" +
      tip +
      "</h3>" +
      all.map(sessionRow).join("") +
      (more ? action("summary", "所有对话", "pulse") : "")
    );
  }
  function duration(a) {
    if (!a.startedAt) return "";
    const end = a.endedAt || (MeshHUD.active.has(a.state) && !offline ? Date.now() : a.updatedAt);
    if (!end || end < a.startedAt) return "";
    const total = Math.floor((end - a.startedAt) / 1000);
    return Math.floor(total / 60) + ":" + String(total % 60).padStart(2, "0");
  }
  function metrics(a) {
    const clock = duration(a);
    const values = [];
    if (clock) values.push(svg("clock") + '<time data-time="' + esc(a.id) + '">' + clock + "</time>");
    if (Number.isFinite(a.tokens)) values.push(svg("token") + a.tokens.toLocaleString("zh-CN") + " Token");
    let html = values.length
      ? '<div class="stat">' + values.join('<span class="divider"></span>') + "</div>"
      : "";
    if (Number.isFinite(a.context)) {
      const pct = cl(a.context, 0, 100);
      html +=
        '<div class="measure">上下文<div class="meter"><div style="width:' +
        pct +
        '%"></div></div><span>' +
        pct +
        "%</span></div>";
    }
    return html;
  }
  function taskRow(g, c) {
    return (
      '<button class="taskline" data-task="' +
      esc(c.id) +
      '">' +
      logo(c.agent) +
      '<span class="taskname">' +
      taskName(g, c) +
      "<small>" +
      esc(c.job) +
      "</small></span>" +
      status(offline ? "unknown" : c.state) +
      svg("next") +
      "</button>"
    );
  }
  const canResume = (g) => native && g.agent === "codex" && g.thread;
  function panel(g) {
    const a = childOf(g, task) || g,
      child = a !== g;
    const name = child ? taskName(g, a) : who(g);
    const top =
      '<div class="head"><div class="identity">' +
      logo(a.agent) +
      name +
      '<span class="role">' +
      (child ? "子代理" : "主控") +
      '</span></div><div class="row">' +
      status(offline ? "unknown" : a.state) +
      close +
      "</div></div>";
    const pin = action("pin", pins.has(g.id) ? "取消固定" : "固定对话", "pin");
    const canFold = MeshHUD.leaves(g, Date.now()).visible.length && selection.shown.includes(g);
    const fold = canFold ? action("fold", folded.has(g.id) ? "展开子代理" : "收起子代理", "fold-icon") : "";
    const open = action(
      "open",
      canResume(g) ? "回到 Codex" : "打开会话画布",
      canResume(g) ? "thread" : "open",
      "link",
    );
    if (mode === "context")
      return (
        top +
        "<h2>" +
        esc(shortName(g)) +
        '</h2><div class="commands">' +
        pin +
        action("details", "主控详情", "pulse") +
        fold +
        open +
        "</div>"
      );
    const back = child
      ? '<button class="originLink" data-detail="' +
        esc(g.id) +
        '">' +
        who(g) +
        esc(shortName(g)) +
        svg("next") +
        "</button>"
      : "";
    let html = top + back + "<h2>" + esc(child ? a.job : shortName(g)) + "</h2>" + metrics(a);
    if (!child) {
      html +=
        '<div class="note">' +
        esc(g.job) +
        (g.children.length ? " · " + g.children.length + " 个子代理" : "") +
        "</div>";
      html += '<div class="buttons">' + pin + fold + open + "</div>";
      if (g.children.length)
        html += '<div class="subgroup root-list">' + g.children.map((c) => taskRow(g, c)).join("") + "</div>";
    } else {
      const from = childOf(g, a.handoffFrom);
      if (from) html += '<div class="note">由 ' + taskName(g, from) + " 转交</div>";
      if (canResume(g)) html += '<div class="buttons">' + open + "</div>";
    }
    const webLabel = child
      ? { wait: "查看审批", verify: "查看复验", error: "查看恢复选项" }[a.state] || "查看任务"
      : "网页画布";
    return (
      html +
      '<div class="foot">' +
      action("summary", "所有对话", "pulse") +
      action("web", webLabel, "open", "link") +
      "</div>"
    );
  }
  function layout() {
    const margin = 8,
      height = innerHeight - 2 * margin;
    const unscaled = home.offsetHeight + (rail.childElementCount ? rail.offsetHeight + 10 : 0);
    const scale = cl(height / unscaled, 0.25, 1);
    home.style.zoom = rail.style.zoom = scale;
    const ht = hud.getBoundingClientRect().height;
    const y = anchor == null ? (innerHeight - ht) / 2 : anchor - home.getBoundingClientRect().height / 2;
    hud.style.top = cl(y, margin, innerHeight - ht - margin) + "px";
    const top = hud.getBoundingClientRect().top;
    for (const tag of $$(".nameTag")) {
      const b = button(tag.dataset.detail)?.getBoundingClientRect();
      if (!b) continue;
      tag.classList.toggle("compact", scale < 0.7);
      tag.style.top = b.top + b.height / 2 - top + "px";
    }
    const card = $(".panel");
    if (card) {
      const target = (mode === "more" ? $("#more") : button(task) || button(focus)) || home;
      const b = target.getBoundingClientRect();
      const cy = b.top + b.height / 2;
      card.firstElementChild.style.maxHeight = Math.max(80, height - 5) + "px";
      const h = card.offsetHeight,
        py = cl(cy - h / 2, margin, innerHeight - margin - h);
      card.style.top = py - top + "px";
      card.style.setProperty("--tip", cl(cy - py, 15, h - 15) + "px");
    }
    if (native) {
      const rects = $$("#home,#rail,.panel,.nameTag")
        .filter((el) => el.offsetHeight)
        .map((el) => {
          const r = el.getBoundingClientRect(),
            bridge = el.matches(".panel,.nameTag") ? 23 : 0;
          return {
            x: r.x - (hud.classList.contains("left") ? bridge : 0),
            y: r.y - 3,
            width: r.width + bridge,
            height: r.height + 6,
          };
        });
      post({ type: "regions", rects });
    }
  }
  function render() {
    const now = Date.now(),
      old = selection.shown.map((g) => g.id);
    selection = MeshHUD.select(groups, { now, previous: old, pins: [...pins], focus });
    const held = holding();
    const more = selection.more,
      warning = more.some((g) => MeshHUD.flag(g, now));
    const list = selection.shown.map((g) => branch(g, held));
    if (more.length)
      list.push(
        '<button id="more" aria-label="其他 ' +
          more.length +
          ' 个主控" class="' +
          (warning ? "attention" : "") +
          '">+' +
          more.length +
          "</button>",
      );
    const markup = list.join('<div class="sep"></div>');
    if (frameKey !== markup) {
      const key = document.activeElement?.dataset.id;
      frameKey = markup;
      rail.innerHTML = markup;
      if (key) button(key)?.focus({ preventScroll: true });
    }
    home.classList.toggle("alone", !markup);
    home.classList.toggle("offline", offline);
    for (const motion of [...activeFlights, ...pending]) {
      if (motion.kind === "create" && !motion.landed) button(motion.to)?.classList.add("appearing");
    }
    if (mode === "more" && !more.length) mode = "summary";
    const g = byId(focus);
    if (!g && ["peek", "detail", "context"].includes(mode)) mode = "summary";
    if (task && !childOf(g, task)) task = "";
    const tags = mode === "titles" ? selection.shown.map(nameTag).join("") : "";
    if (tags !== showKey) {
      titles.innerHTML = tags;
      showKey = tags;
    }
    const pop = ["more", "summary"].includes(mode)
      ? summary()
      : ["peek", "detail", "context"].includes(mode) && g
        ? panel(g)
        : "";
    const html = pop
      ? '<aside class="glass panel ' + mode + '"><div class="content">' + pop + "</div></aside>"
      : "";
    if (html !== viewKey) {
      const pos = $(".content")?.scrollTop || 0;
      viewKey = html;
      panels.innerHTML = html;
      if ($(".content")) $(".content").scrollTop = pos;
    }
    $$(".agent").forEach((b) => (b.dataset.lit = b.dataset.id === (task || focus)));
    home.setAttribute("aria-expanded", String(mode === "summary"));
    layout();
  }
  function show(next = "rest", id = "", child = "") {
    clearTimeout(leaveTimer);
    clearTimeout(hoverTimer);
    if ($(".content") && (focus !== id || task !== child || next !== mode)) $(".content").scrollTop = 0;
    mode = next;
    focus = id;
    task = child;
    render();
  }
  function notify(message) {
    clearTimeout(noticeTimer);
    connection.textContent = message;
    connection.hidden = false;
    noticeTimer = setTimeout(() => (connection.hidden = true), 3000);
  }
  function route(g, kind = "web", child = null) {
    if (native) {
      post({
        type: kind,
        session: g?.id || "",
        controller: g?.agent || "",
        thread: g?.thread || "",
        canvas: child?.canvas || "",
        node: child?.node || "",
      });
    } else {
      const url = new URL("/", location.href);
      if (g) url.searchParams.set("session", g.id);
      if (child) {
        url.searchParams.set("canvas", child.canvas);
        url.searchParams.set("node", child.node);
      }
      window.open(url.href, "_blank", "noopener,noreferrer");
    }
    show();
  }
  function tap(action) {
    const g = byId(focus);
    if (action === "close") show();
    else if (action === "quit") post({ type: "quit" });
    else if (action === "web") route(g, "web", childOf(g, task));
    else if (action === "summary") show("summary");
    else if (action === "side") {
      const left = !hud.classList.contains("left");
      window.meshDock(left);
      post({ type: "side", left });
    } else if (g) {
      if (action === "open") route(g, "open");
      if (action === "details") show("detail", g.id);
      if (action === "pin") {
        if (pins.has(g.id)) pins.delete(g.id);
        else if (pins.size >= 4) {
          notify("已固定 4 个对话，请先取消一个");
          return;
        } else pins.add(g.id);
        save("pins", [...pins]);
        show("titles");
      }
      if (action === "fold") {
        if (folded.has(g.id)) folded.delete(g.id);
        else folded.add(g.id);
        cancelFlights();
        show("titles");
      }
    }
  }
  function leave() {
    clearTimeout(hoverTimer);
    clearTimeout(leaveTimer);
    if (mode === "peek" || mode === "titles") leaveTimer = setTimeout(() => show(), 230);
  }
  hud.addEventListener("click", (e) => {
    const b = e.target.closest("button");
    if (!b) return;
    const data = b.dataset;
    if (data.action) return tap(data.action);
    if (data.detail) return show("detail", data.detail);
    if (data.task) return show("detail", focus, data.task);
    if (b === home) {
      if (!dragged || !e.detail) show(mode === "summary" ? "rest" : "summary");
      dragged = false;
      return;
    }
    if (b.id === "more") return show(mode === "more" ? "rest" : "more");
    const id = b.closest(".tree")?.dataset.group;
    if (!id) return;
    if (b.classList.contains("parent")) route(byId(id), "open");
    else show("detail", id, data.id);
  });
  hud.addEventListener("contextmenu", (e) => {
    e.preventDefault();
    const id = e.target.closest(".tree")?.dataset.group || e.target.closest(".nameTag")?.dataset.detail;
    if (id) show("context", id);
    else show("summary");
  });
  rail.addEventListener("pointerover", (e) => {
    const b = e.target.closest(".agent");
    if (e.pointerType === "touch" || drag || !["rest", "peek", "titles"].includes(mode)) return;
    clearTimeout(leaveTimer);
    if (b && b.contains(e.relatedTarget)) return;
    clearTimeout(hoverTimer);
    if (mode === "rest" || (mode === "peek" && b && task !== b.dataset.id)) show("titles");
    if (!busyMotion() && b?.matches(".child")) {
      const id = b.closest(".tree").dataset.group;
      hoverTimer = setTimeout(() => {
        if (b.isConnected) show("peek", id, b.dataset.id);
      }, 420);
    }
  });
  rail.addEventListener("pointerout", (e) => {
    if (e.target.closest(".agent")?.contains(e.relatedTarget)) return;
    clearTimeout(hoverTimer);
    if (!rail.contains(e.relatedTarget)) leave();
  });
  for (const box of [titles, panels]) {
    box.addEventListener("pointerover", () => {
      clearTimeout(hoverTimer);
      clearTimeout(leaveTimer);
    });
    box.addEventListener("pointerleave", leave);
  }
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") show();
  });
  document.addEventListener("pointerdown", (e) => {
    if (!e.target.closest("#hud")) show();
  });
  home.addEventListener("pointerdown", (e) => {
    if (e.button !== 0) return;
    dragged = false;
    if (native) {
      post({ type: "drag" });
      return;
    }
    drag = [e.clientX, e.clientY];
    home.setPointerCapture(e.pointerId);
  });
  home.addEventListener("pointermove", (e) => {
    if (!drag || Math.hypot(e.clientX - drag[0], e.clientY - drag[1]) < 5) return;
    dragged = true;
    window.meshDock(e.clientX < innerWidth / 2, e.clientY);
  });
  home.addEventListener("lostpointercapture", () => (drag = null));
  window.meshDock = (left, y) => {
    if (Number.isFinite(y)) {
      anchor = y;
      save("anchor", anchor);
    }
    hud.classList.toggle("left", !!left);
    save("left", !!left);
    layout();
  };
  window.addEventListener("resize", layout);
  // Batch neighboring flights. A child remains on screen until its own reply
  // lands, even if the provider started and finished between two refreshes.
  function animateBatch() {
    const batch = pending.splice(0, 2);
    // Parallel dispatches may share a controller. A reply must wait for
    // its own outbound flight or a handoff to the same target to land.
    if (
      batch.length === 2 &&
      (batch[0].to === batch[1].from || batch[0].from === batch[1].to || batch[0].to === batch[1].to)
    )
      pending.unshift(batch.pop());
    activeFlights = batch;
    render();
    for (const [i, event] of [...batch].entries()) {
      event.timer = setTimeout(() => {
        const from = button(event.from),
          to = button(event.to);
        const done = () => {
          event.landed = true;
          button(event.to)?.classList.remove("appearing");
          activeFlights = activeFlights.filter((f) => f !== event);
          if (activeFlights.length) return;
          if (pending.length) {
            animateBatch();
            return;
          }
          if (buffered) {
            const data = buffered;
            buffered = null;
            accept(data);
            return;
          }
          render();
        };
        if (!from || !to || !byId(event.group)) {
          done();
          return;
        }
        event.stop = meshFlight(
          event,
          from,
          to,
          rail,
          hud.classList.contains("left"),
          identity(byId(event.group)).tint,
          done,
        );
      }, i * 260);
    }
  }
  function cancelFlights() {
    for (const f of activeFlights) {
      clearTimeout(f.timer);
      f.stop?.();
    }
    pending = [];
    activeFlights = [];
    $$(".appearing").forEach((b) => b.classList.remove("appearing"));
    if (buffered) {
      groups = buffered.sessions;
      lastSnapshot = groups;
      lastAt = Date.now();
      buffered = null;
    }
  }
  function accept(data) {
    if (busyMotion()) {
      buffered = data;
      return;
    }
    const now = Date.now();
    groups = data.sessions;
    const changes = MeshHUD.transitions(lastSnapshot, groups, lastAt, now);
    lastSnapshot = groups;
    lastAt = now;
    if (!reduced.matches && now >= quietUntil && !document.hidden && ["rest", "titles"].includes(mode)) {
      const visible = MeshHUD.select(groups, {
        now,
        pins: [...pins],
        previous: selection.shown.map((g) => g.id),
      }).shown;
      pending = changes
        .filter((e) => !folded.has(e.group) && visible.some((g) => g.id === e.group))
        .slice(0, 6);
    }
    if (pending.length) {
      show();
      animateBatch();
    } else render();
    document.documentElement.dataset.ready = "true";
  }
  let loading = false,
    again = false,
    source,
    timer,
    epoch = 0;
  async function refresh() {
    if (loading) {
      again = true;
      return;
    }
    loading = true;
    clearTimeout(timer);
    const version = epoch,
      abort = new AbortController(),
      deadline = setTimeout(() => abort.abort(), 7000);
    try {
      const response = await fetch("/api/hud", { cache: "no-store", signal: abort.signal });
      if (!response.ok) throw Error("HTTP " + response.status);
      const data = await response.json();
      if (version !== epoch) return;
      if (!Array.isArray(data.sessions)) throw Error("Invalid snapshot");
      if (offline) {
        lastSnapshot = null;
        notify("已恢复连接");
      }
      offline = false;
      accept(data);
    } catch (error) {
      if (version !== epoch) return;
      if (!offline) notify("连接中断，正在重连");
      cancelFlights();
      offline = true;
      lastSnapshot = null;
      render();
    } finally {
      clearTimeout(deadline);
      loading = false;
      timer = setTimeout(refresh, again ? 100 : offline ? 3000 : 12000);
      again = false;
    }
  }
  function connect() {
    source?.close();
    source = new EventSource("/api/stream");
    source.addEventListener("update", () => {
      if (loading) {
        again = true;
        return;
      }
      clearTimeout(timer);
      timer = setTimeout(refresh, 90);
    });
    source.addEventListener("open", refresh);
  }
  window.meshWake = () => {
    epoch++;
    quietUntil = Date.now() + 2500;
    cancelFlights();
    lastSnapshot = null;
    connect();
    refresh();
  };
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) {
      cancelFlights();
      render();
    } else window.meshWake();
  });
  window.addEventListener("pagehide", () => {
    source?.close();
    clearTimeout(timer);
    cancelFlights();
  });
  window.addEventListener("pageshow", (e) => {
    if (e.persisted) window.meshWake();
  });
  let lastTick = Date.now();
  setInterval(() => {
    const now = Date.now();
    if (now - lastTick > 15000 && !document.hidden) window.meshWake();
    lastTick = now;
    if (busyMotion() || drag || document.hidden) return;
    const next = MeshHUD.select(groups, {
      now,
      pins: [...pins],
      previous: selection.shown.map((g) => g.id),
      focus,
    });
    const ids = (list) => list.map((a) => a.id).join("|");
    if (ids(selection.shown) !== ids(next.shown) || ids(selection.more) !== ids(next.more)) render();
    for (const clock of $$("[data-time]")) {
      const g = byId(focus),
        a = childOf(g, clock.dataset.time) || g;
      if (a) clock.textContent = duration(a);
    }
  }, 1000);
  document.body.classList.toggle("browser", !native);
  $("#browser").hidden = native;
  window.meshDock(load("left", false));
  post({ type: "side", left: hud.classList.contains("left") });
  render();
  connect();
  refresh();
})();
