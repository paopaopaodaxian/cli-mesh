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
      card.appendChild(el('div', controller.model + ' · 包含本对话中未通过 Mesh 派发的工作。', {marginTop:'6px',color:'#65738a'}));
    } else {
      card.appendChild(el('div', '没有可核实的主控用量记录。', {marginTop:'5px', color:'#65738a'}));
    }
    root.appendChild(card);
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
