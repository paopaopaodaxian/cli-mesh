"use strict";
window.initIssues = function ({api, element, statusChip, fullTime, refresh, show, toast}) {
  const dialog = document.getElementById("issueDialog");
  const body = document.getElementById("issueBody");
  const message = document.getElementById("issueMessage");
  const filter = document.getElementById("issueFilters");
  let requestId = 0, current, session, items, tab, busy = false;

  function button(label, fn, cls = "button small") {
    const b = element("button", cls, label);
    b.type = "button";
    b.onclick = fn;
    return b;
  }

  function row(host, s, selected) {
    if (!s.canvas_count && Object.hasOwn(s, "controller_usage")) {
      host.replaceChildren(element("span", "status-chip idle", "仅主控"));
      return;
    }
    const cid = selected || s.current_canvas_id;
    const active = Object.hasOwn(s.issue_canvases || {}, cid) ? s.issue_canvases[cid] : null;
    const live = ["running","review","queued"].includes(s.status);
    const status = !live && active ? active.status : s.status;
    const badge = statusChip(status);
    if (status === "failed" || status === "blocked") badge.textContent = active?.issue_label || "执行异常";
    host.replaceChildren(badge);
    const count = s.current_open + s.history_open;
    const here = active?.open ?? s.current_open;
    const history = count - here;
    if (!count && !s.resolved_nodes) return;
    const label = history && !here ? "历史异常 " + history :
      count ? (history ? "全部异常 " : "当前异常 ") + count : (status === "resolved" ? "查看记录" : "已解决 " + s.resolved_nodes);
    const link = button(label, () => open(s,cid), "issue-link" + (count ? "" : " settled"));
    link.title = "当前异常 " + here + " · 历史异常 " + history + " · 已解决 " + s.resolved_nodes;
    link.setAttribute("aria-haspopup","dialog");
    host.appendChild(link);
  }

  async function open(s, cid, target) {
    session = s;
    current = cid;
    document.getElementById("issueSession").textContent = s.title || s.session_id;
    filter.replaceChildren();
    body.replaceChildren();
    message.textContent = "正在读取异常…";
    if (!dialog.open) dialog.showModal();
    await load(target);
  }

  async function load(target) {
    const seq = ++requestId;
    try {
      const result = await api("/api/sessions/" + encodeURIComponent(session.session_id) + "/issues");
      if (seq !== requestId || !dialog.open) return;
      items = result.items;
      const focus = target && items.find(i => i.node_id === target && i.canvas_id === current);
      tab = (focus ? focus.resolution?.resolved : items.every(i => i.resolution?.resolved)) ? "resolved" : "open";
      render();
      if (focus) body.querySelector('[data-focused="true"]')?.scrollIntoView({block:"nearest"});
      function render() {
        message.textContent = "";
        filter.replaceChildren();
        body.replaceChildren();
        const closed = items.filter(i => i.resolution?.resolved).length;
        for (const [key,title,num] of [["open","待处理",items.length-closed],["resolved","已解决",closed]]) {
          const choose = button(title+" "+num, () => { if (!busy) { tab=key; render(); } }, "issue-filter");
          choose.setAttribute("aria-pressed",String(tab === key));
          filter.appendChild(choose);
        }
        for (const i of items) {
          if (Boolean(i.resolution?.resolved) !== (tab === "resolved")) continue;
          const card = element("section","issue-card");
          if (i === focus) card.dataset.focused = "true";
          const head = element("div","issue-meta");
          const chip = statusChip(i.status);
          if (i.issue_label) chip.textContent=i.issue_label;
          head.append(chip, element("span","",i.canvas_id === current ? "当前画布" : "历史画布"),
                      element("span","",i.canvas_name || i.canvas_id));
          card.append(head, element("h3","",i.label || i.node_id),
                      element("p","issue-reason",i.reason || "未记录原因，可查看节点日志"));
          const info = [i.cli,"第 "+i.attempt+" 次",i.at && fullTime(i.at)].filter(Boolean);
          if (i.verify_exit_code != null) info.push("验收退出码 "+i.verify_exit_code);
          else if (i.exit_code != null) info.push("退出码 "+i.exit_code);
          card.appendChild(element("p","issue-meta",info.join(" · ")));
          const actions = element("div","issue-actions");
          actions.appendChild(button("查看节点",async () => {
            dialog.close();
            try { await show(i); } catch (e) { toast(e.message,"error"); }
          }));
          if (i.resolution?.resolved) {
            card.appendChild(element("p","issue-record","已解决 · "+fullTime(i.resolution.at)+
              (i.resolution.note ? " · "+i.resolution.note : "")));
            actions.appendChild(button("重新打开", () => update(i,"reopen")));
          } else {
            const note = element("input","issue-note");
            note.placeholder = "解决说明（选填）";
            note.setAttribute("aria-label",note.placeholder);
            note.maxLength = 500;
            actions.append(note,button("标记为已解决", () => update(i,"resolve",note.value),"button small primary"));
          }
          card.appendChild(actions);
          body.appendChild(card);
        }
        if (!body.childElementCount) body.appendChild(element("p","issue-meta",tab === "open" ? "暂无待处理异常" : "暂无已解决记录"));
      }
      async function update(item,action,note="") {
        if (busy || seq !== requestId) return;
        busy = true;
        const controls = [...body.querySelectorAll("button,input")];
        controls.forEach(control => control.disabled = true);
        const path = [item.session_id,item.canvas_id,item.node_id].map(encodeURIComponent).join("/");
        message.textContent = "正在保存…";
        try {
          await api("/api/nodes/"+path+"/resolution", {method:"POST", headers:{"X-CLI-Mesh-Review":"1"},
            body:JSON.stringify({action,note,revision:item.revision})});
          if (seq === requestId && dialog.open) {
            await load();
            if (dialog.open) message.textContent = action === "resolve" ? "已标记解决，原执行结果保留。" : "已重新打开。";
          }
          await refresh();
        } catch (err) {
          if (seq === requestId) message.textContent = err.message;
        } finally {
          controls.forEach(control => control.disabled = false);
          busy = false;
        }
      }
    } catch (err) {
      if (seq === requestId) message.textContent = err.message;
    }
  }

  function drawer(node, latest, s) {
    const box = document.getElementById("issueDrawer");
    box.replaceChildren();
    box.hidden = !["failed","blocked"].includes(node.status);
    if (box.hidden) return;
    const record = node.resolution;
    if (record?.resolved) box.appendChild(element("span","issue-record",
      "已标记解决 · "+fullTime(record.at)+(record.note ? " · "+record.note : "")));
    if (latest && s) box.appendChild(button(record?.resolved ? "查看解决记录" : "处理异常",
      () => open(s,node.canvas_id,node.node_id)));
  }
  document.getElementById("issueClose").onclick = () => dialog.close();
  document.getElementById("issueReload").onclick = () => { if (!busy) void load(); };
  dialog.onclose = () => { ++requestId; };
  return {row,drawer};
};
