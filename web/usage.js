(function () {
  'use strict';

  function el(tag, value, styles) {
    const node = document.createElement(tag);
    if (value != null) node.textContent = String(value);
    if (styles) Object.assign(node.style, styles);
    return node;
  }
  function text(value) { return value == null || value === '' ? '—' : String(value); }
  function format(value) {
    const number = Number(value);
    return (Number.isFinite(number) ? number : 0).toLocaleString('zh-CN');
  }
  function section(parent, title) {
    const box = el('section', null, { marginTop: '12px' });
    box.appendChild(el('div', title, { color: '#581c87', fontSize: '12px', fontWeight: '700', marginBottom: '5px' }));
    parent.appendChild(box);
    return box;
  }
  function empty(parent, message) {
    parent.appendChild(el('div', message, { padding: '12px 8px', border: '1px dashed #ddd6fe', borderRadius: '7px', color: '#64748b', textAlign: 'center', background: '#fcfaff' }));
  }
  function metric(parent, label, value, color) {
    const box = el('div', null, { minWidth: '0' });
    box.appendChild(el('div', label, { color: '#64748b', fontSize: '11px' }));
    box.appendChild(el('div', format(value), { color: color || '#3b2d4d', fontSize: '14px', fontWeight: '700', fontVariantNumeric: 'tabular-nums', overflowWrap: 'anywhere' }));
    parent.appendChild(box);
  }

  window.renderSoloUsage = function (host, session) {
    const usage = session.controller_usage;
    const card = el('section');
    card.className = 'solo-usage';
    card.appendChild(el('h2', session.initiator + ' 主控 · 整段对话'));
    host.replaceChildren(card);
    if (!usage) {
      card.appendChild(el('div', '暂无可核实的 Token 读数，本地日志记录用量后会自动更新。'));
      return;
    }
    const total = el('div', format(usage.total_tokens));
    total.className = 'solo-total';
    card.append(el('div', usage.model), total, el('div', '累计实报 Token'));
    const bar = el('div');
    bar.className = 'solo-bar';
    bar.setAttribute('aria-hidden', 'true');
    const values = el('div');
    values.className = 'solo-values';
    const parts = [
      ['缓存读取', usage.cached_tokens, 'var(--green)'],
      ['未缓存输入', Math.max(0, usage.input_tokens - usage.cached_tokens), 'var(--accent)'],
      ['输出', usage.output_tokens, 'var(--amber)']
    ];
    for (const [label, count, color] of parts) {
      bar.appendChild(el('span', null, { flex: String(count), background: color }));
      const item = el('div');
      item.append(el('span', null, { background: color }), label, el('strong', format(count)));
      values.appendChild(item);
    }
    const note = el('div', '输入共 ' + format(usage.input_tokens) + ' Token，已包含缓存读取。'
      + '本对话暂未派发任务。');
    note.className = 'solo-note';
    card.append(bar, values, note);
  };

  window.renderUsage = function (host, data) {
    data = data && typeof data === 'object' ? data : {};
    const models = Array.isArray(data.models) ? data.models : [];
    const tasks = (Array.isArray(data.tasks) ? data.tasks : []).filter(function (task) {
      return task && String(task.cli || '').trim().toLowerCase() !== 'shell';
    });
    const root = el('div', null, { boxSizing: 'border-box', width: '100%', padding: '14px', background: '#fff', color: '#3b2d4d', font: '12px/1.45 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif', overflowWrap: 'anywhere', wordBreak: 'break-word' });
    const controller = data.controller_usage;
    const card = el('div', null, {background:'#f3f5fa',padding:'14px 16px',borderRadius:'11px',marginBottom:'18px'});
    const headingText = (data.controller || '当前') + ' 主控 · 整段对话';
    card.appendChild(el('strong', headingText, {color:'#334155',fontSize:'13px'}));
    if (controller) {
      const row = el('div', null, {display:'grid',gridTemplateColumns:'repeat(3,minmax(0,1fr))',gap:'8px',marginTop:'9px'});
      metric(row, '主控实报总量', controller.total_tokens);
      metric(row, '其中缓存读取', controller.cached_tokens);
      metric(row, '其中输出', controller.output_tokens);
      card.appendChild(row);
      const stats = controller.cache_stats;
      if (stats) {
        const line = '输入未命中缓存 ' + format(controller.input_tokens-controller.cached_tokens)
          + ' · 零缓存请求 ' + format(stats.cold_requests) + ' / ' + format(stats.requests)
          + ' 次，涉及 ' + format(stats.cold_input_tokens) + ' 输入 Token'
          + ' · 单次最大输入 ' + format(stats.max_context);
        card.appendChild(el('div', line, {marginTop:'8px',color:'#475569'}));
      }
      card.appendChild(el('div', controller.model + ' · 包含本对话中未通过 Mesh 派发的工作。', {marginTop:'6px',color:'#65738a'}));
    } else {
      card.appendChild(el('div', '没有可核实的主控用量记录。', {marginTop:'5px', color:'#65738a'}));
    }
    root.appendChild(card);
    if (data.controller_only) {
      root.appendChild(el('div', '本对话仅有主控记录，暂无派发任务。'));
      host.replaceChildren(root);
      return;
    }
    const heading = el('div', null, { display: 'flex', alignItems: 'flex-start', justifyContent: 'space-between', gap: '8px' });
    const title = el('div', null, { minWidth: '0' });
    title.appendChild(el('div', '派发任务', { color: '#4c1d95', fontSize: '15px', fontWeight: '700' }));
    title.appendChild(el('div', '含重试，单独统计。实报中缓存读取 ' + format(data.cached_tokens) + ' tokens', { color: '#64748b', fontSize: '11px', marginTop: '2px' }));
    heading.appendChild(title);
    heading.appendChild(el('span', text(data.controller), { flex: '0 0 auto', padding: '3px 8px', borderRadius: '999px', background: '#f3e8ff', color: '#6b21a8', fontWeight: '600' }));
    root.appendChild(heading);
    const summary = el('div', null, { display: 'grid', gridTemplateColumns: 'repeat(3,minmax(0,1fr))', gap: '6px', marginTop: '11px', padding: '9px', borderRadius: '8px', background: '#faf5ff', border: '1px solid #ede9fe' });
    metric(summary, '实报 tokens', data.actual_tokens, '#6d28d9');
    metric(summary, '估算 tokens', data.estimated_tokens, '#7e22ce');
    metric(summary, '未统计节点', data.unmeasured, '#5b4670');
    root.appendChild(summary);

    const modelSection = section(root, '按模型汇总');
    if (!models.length) empty(modelSection, '暂无模型用量记录');
    else {
      const table = el('table', null, { width: '100%', borderCollapse: 'collapse', tableLayout: 'fixed', fontSize: '11px' });
      const head = el('tr');
      ['模型', '运行', '实报', '估算'].forEach(function (label, index) {
        const cell = el('th', label, { width: index ? '19%' : '43%', padding: '5px 4px', borderBottom: '1px solid #e9d5ff', color: '#7e6b91', textAlign: index ? 'right' : 'left', fontWeight: '600', verticalAlign: 'bottom' });
        head.appendChild(cell);
      });
      const thead = el('thead'); thead.appendChild(head); table.appendChild(thead);
      const body = el('tbody');
      models.forEach(function (model) {
        model = model && typeof model === 'object' ? model : {};
        const row = el('tr');
        [text(model.model || '未识别'), format(model.runs), format(model.actual_tokens), format(model.estimated_tokens)].forEach(function (value, index) {
          row.appendChild(el('td', value, { padding: '6px 4px', borderBottom: '1px solid #f3e8ff', color: index > 1 ? '#6d28d9' : '#3b2d4d', textAlign: index ? 'right' : 'left', verticalAlign: 'top', fontVariantNumeric: 'tabular-nums' }));
        });
        body.appendChild(row);
      });
      table.appendChild(body); modelSection.appendChild(table);
    }

    const sessionSection = section(root, '按会话汇总');
    const sessions = (Array.isArray(data.sessions) ? data.sessions : []).filter(function (session) {
      return session && typeof session === 'object';
    });
    if (!sessions.length) empty(sessionSection, '暂无会话用量记录');
    else {
      sessionSection.appendChild(el('div', '仅统计能识别会话 ID 的派发记录，已包含在上方总量中。', { color: '#64748b', fontSize: '11px', marginBottom: '4px' }));
      const cliNames = { deepseek: 'DeepSeek', kimi: 'Kimi' };
      const groups = Object.create(null);
      sessions.forEach(function (session) {
        const key = String(session.cli || '').trim().toLowerCase() || 'unknown';
        (groups[key] = groups[key] || []).push(session);
      });
      const keys = ['deepseek', 'kimi'].filter(function (key) { return groups[key]; })
        .concat(Object.keys(groups).filter(function (key) { return key !== 'deepseek' && key !== 'kimi'; }));
      keys.forEach(function (key) {
        const list = groups[key];
        const group = el('div', null, { marginTop: '8px', padding: '8px', borderRadius: '9px', background: '#faf5ff', border: '1px solid #ede9fe' });
        group.appendChild(el('div', (cliNames[key] || (key === 'unknown' ? '未识别' : key)) + ' · ' + list.length + ' 个会话', { color: '#5b21b6', fontSize: '12px', fontWeight: '700', marginBottom: '2px' }));
        list.forEach(function (session) {
          const rawId = session.id == null ? '' : String(session.id);
          const short = rawId.replace(/^session[-_]/, '').slice(0, 8);
          const item = el('div', null, { marginTop: '6px', padding: '8px', border: '1px solid #ede9fe', borderRadius: '8px', background: '#fffeff' });
          const idLine = el('div', '会话 ' + short, { color: '#4c1d95', fontWeight: '650', fontVariantNumeric: 'tabular-nums' });
          idLine.title = rawId || '未识别会话';
          item.appendChild(idLine);
          item.appendChild(el('div', (session.lane ? '工作线 ' + session.lane : '独立会话') + ' · 第 ' + text(session.turn) + ' 轮 · 复用 ' + format(session.reuses) + ' 次', { color: '#64748b', fontSize: '11px', marginTop: '2px' }));
          const stats = el('div', null, { display: 'grid', gridTemplateColumns: 'repeat(3,minmax(0,1fr))', gap: '7px 8px', marginTop: '7px' });
          metric(stats, '实报总量', session.actual_tokens, '#6d28d9');
          metric(stats, '输入（含缓存）', session.input_tokens);
          metric(stats, '输出', session.output_tokens);
          metric(stats, '缓存读取', session.cached_tokens);
          metric(stats, '估算', session.estimated_tokens, '#7e22ce');
          metric(stats, '未统计', session.unmeasured, '#5b4670');
          item.appendChild(stats);
          group.appendChild(item);
        });
        sessionSection.appendChild(group);
      });
      sessionSection.appendChild(el('div', '缓存读取已计入输入。估算量不计入实报总量。', { marginTop: '7px', color: '#64748b', fontSize: '11px', lineHeight: '1.5' }));
    }

    const taskSection = section(root, '按任务明细');
    if (!tasks.length) empty(taskSection, '暂无任务用量明细');
    tasks.forEach(function (task) {
      const card = el('div', null, { padding: '8px', marginTop: '6px', border: '1px solid #ede9fe', borderRadius: '8px', background: '#fffeff' });
      card.appendChild(el('div', text(task.label), { color: '#4c1d95', fontWeight: '650' }));
      card.appendChild(el('div', [text(task.cli), text(task.model), text(task.canvas_id), text(task.node_id)].join(' · '), { color: '#64748b', fontSize: '11px', marginTop: '2px' }));
      const stats = el('div', null, { display: 'grid', gridTemplateColumns: 'repeat(4,minmax(0,1fr))', gap: '5px', marginTop: '7px' });
      metric(stats, '运行（含重试）', task.runs);
      metric(stats, '实报 tokens', task.actual_tokens, '#6d28d9');
      metric(stats, '估算 tokens', task.estimated_tokens, '#7e22ce');
      metric(stats, '未统计', task.unmeasured);
      card.appendChild(stats); taskSection.appendChild(card);
    });
    root.appendChild(el('div', '未统计包括缺少记录的历史和同步任务。Shell 不计。估算仅覆盖可见文本，实际费用以服务商账单为准。', { marginTop: '12px', color: '#64748b', fontSize: '11px', lineHeight: '1.55' }));
    host.replaceChildren(root);
  };
})();
