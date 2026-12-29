"use strict";
window.initReviews = function ({ api, show, refresh, toast }) {
  const el = id => document.getElementById(id);
  const inbox = el('reviewInbox'), dialog = el('decisionDialog');
  const approve = el('approveReview'), reject = el('rejectReview'), error = el('reviewError');
  const reason = el('decisionReason');
  let active = null, busy = false, seq = 0, inboxSeq = 0;
  const path = n => '/api/nodes/' + [n.session_id,n.canvas_id,n.node_id].map(encodeURIComponent).join('/');
  function label(n) {
    return ({ isolated:'隔离副本', integration:'集中复验', shared:'普通任务' })[n.workspace_mode] || '任务';
  }
  async function load() {
    const id = ++inboxSeq;
    try {
      const {items} = await api('/api/reviews');
      if (id !== inboxSeq) return;
      el('reviewCount').textContent = items.length;
      el('reviewButton').classList.toggle('has-review', !!items.length);
      el('pendingReviews').replaceChildren();
      if (!items.length) el('pendingReviews').textContent = '当前没有待确认的任务。';
      for (const item of items) {
        const button = document.createElement('button');
        button.className = 'review-row';
        const title = document.createElement('strong'), detail = document.createElement('span');
        title.textContent = item.label;
        detail.textContent = [label(item),'第 '+item.attempt+' 次',item.canvas_id].join(' · ');
        button.append(title,detail);
        button.onclick = async () => { inbox.close(); await show(item); };
        el('pendingReviews').append(button);
      }
    } catch(e) { if (inbox.open) el('pendingReviews').textContent = e.message; }
  }
  function render(node, current) {
    const decision = node.decision;
    el('decisionRecord').hidden = !decision;
    let record = '';
    if (decision) {
      record = decision.applied ? '已批准并写入原目录' : decision.action === 'approve' ? '已批准' : '已驳回';
      if (decision.reason) record += ' · ' + decision.reason;
    }
    el('decisionRecord').textContent = record;
    const pending = current && node.status === 'review';
    el('openReview').hidden = !pending;
    el('rerunButton').hidden = pending;
    if (pending) el('openReview').onclick = () => inspect(node);
    const host = el('delivery');
    const key = JSON.stringify([node.run_id,node.handoff,node.delivery,node.inputs,node.workspace]);
    if (host.dataset.key !== key) {
      window.renderDelivery(host,node);
      host.dataset.key = key;
    }
  }
  function displayDiff(text) {
    const pre = el('reviewDiff');
    pre.replaceChildren();
    pre.hidden = !text;
    if (!text) return;
    const lines = text.split('\n');
    for (const raw of lines) {
      const line = raw.replace(/^index ([0-9a-f]{8})[0-9a-f]+\.\.([0-9a-f]{8})[0-9a-f]+/, 'index $1..$2');
      const code = document.createElement('span');
      code.textContent = line + '\n';
      if (line.startsWith('+')) code.className = 'added';
      else if (line.startsWith('-')) code.className = 'removed';
      else if (line.startsWith('diff --git') || line.startsWith('@@')) code.className = 'chunk';
      pre.append(code);
    }
    pre.scrollTop = 0;
  }
  async function inspect(node) {
    const id = ++seq;
    active = node;
    const merging = node.workspace_mode === 'integration';
    el('reviewTitle').textContent = node.label;
    el('reviewScope').textContent = label(node) + ' · 第 ' + node.attempt + ' 次 · ' + node.run_id.slice(0,10);
    el('reviewNotice').textContent = merging
      ? '批准后将变更写入原目录，保留为未提交改动。不会提交或推送。'
      : node.workspace_mode === 'isolated' ? '批准后允许下游使用该副本的成果，原仓库保持不变。'
      : '普通任务已经在原目录执行。驳回会阻止下游继续，不会撤销已有修改。';
    const ref = node.workspace?.base_ref;
    el('reviewTarget').textContent = node.cwd + (ref ? ' · ' + ref + ' @ ' + node.workspace.base_sha.slice(0, 10) : '');
    el('reviewCheck').textContent = node.verify_cmd ? '验收命令已通过 · ' + node.verify_cmd : '本轮未配置验收命令';
    el('reviewFiles').textContent = (node.handoff?.changed_files || []).join('、');
    el('reviewRisks').textContent = (node.handoff?.open_risks || []).join(' · ');
    approve.textContent = merging ? '批准并写回' : '批准';
    approve.disabled = true;
    reject.disabled = false;
    reason.value = '';
    error.textContent = '';
    displayDiff('');
    dialog.showModal();
    try {
      const data = await api(path(node)+'/preview?run_id='+encodeURIComponent(node.run_id));
      if (id !== seq || !dialog.open) return;
      displayDiff(data.diff);
      if (data.truncated) error.textContent = '仅显示前 160 KB。请先在本机检查完整补丁，再用 CLI 确认。';
      approve.disabled = data.truncated;
    } catch(e) { if (id === seq) error.textContent = e.message; }
  }
  async function decide(action) {
    if (!active || busy) return;
    if (action === 'reject' && !reason.value.trim()) {
      error.textContent = '请填写驳回原因。'; reason.focus(); return;
    }
    const node = active;
    busy = true;
    const disabled = approve.disabled;
    approve.disabled = reject.disabled = el('cancelReview').disabled = true;
    try {
      const result = await api(path(node)+'/decision',{method:'POST',headers:{'X-CLI-Mesh-Review':'1'},
        body:JSON.stringify({run_id:node.run_id,action,reason:reason.value.trim()})});
      dialog.close();
      toast(result.decision.applied ? '变更已写入原目录，尚未提交' : action==='approve' ? '已批准' : '已驳回');
      await refresh();
    } catch(e) { error.textContent = e.message; }
    finally {
      busy = false;
      approve.disabled = disabled;
      reject.disabled = el('cancelReview').disabled = false;
    }
  }
  dialog.oncancel = e => { if (busy) e.preventDefault(); };
  dialog.onclose = () => { ++seq; active = null; };
  el('reviewButton').onclick = () => { inbox.showModal(); void load(); };
  el('closeInbox').onclick = () => inbox.close();
  el('cancelReview').onclick = () => dialog.close();
  approve.onclick = () => decide('approve');
  reject.onclick = () => decide('reject');
  return {load,render};
};
