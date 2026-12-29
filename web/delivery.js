(function () {
  'use strict';

  // The discussion answer and execution log have independent retention limits.
  window.nodeOutput = function (node, data, showLog, expanded) {
    const answer = typeof node.delivery?.answer === 'string' ? node.delivery.answer : '';
    const log = typeof data?.log === 'string' ? data.log : (data?.lines || []).join('\n');
    const body = Boolean(answer && !showLog);
    const source = body ? answer : log;
    const live = !body && ['queued', 'running'].includes(node.status);
    const notices = [];
    // codex_stream._safe_display caps each answer independently of log rotation.
    // Check the message boundary, including for logs with a fallback status line.
    const clipped = node.cli === 'codex' && /…\n?$/.test(log) &&
      /^(?:\[(?:Codex|cli-mesh)\] [^\n]*\n)*[\s\S]{4000}…\n?$/u.test(log);
    const pruned = data?.log_pruned ?? node.log_pruned;
    const truncated = data?.log_truncated ?? node.log_truncated;
    if (body) {
      if (node.delivery.truncated) notices.push('讨论正文已截断，只能查看和复制已保留的内容。');
      else if (clipped || truncated) notices.push('执行日志已截断，讨论正文已完整保存。');
      else if (pruned) notices.push('执行日志已回收，讨论正文已完整保存。');
    } else {
      if (pruned) notices.push('该节点日志已被回收清理，历史输出不可用。');
      if (truncated) notices.push('日志超过 2 MB，已截断。仅保留开头 200 行和最近 800 行。');
      if (clipped) notices.push('日志中的 Codex 回答已截断，只保留前 4,000 个字符。' +
        (answer && !node.delivery.truncated ? '切换到讨论正文可查看全文。' : ''));
      if (node.delivery?.truncated && !answer) notices.push('讨论正文已截断，当前仅提供执行日志。');
    }
    const partial = body ? Boolean(node.delivery.truncated) : Boolean(pruned || truncated || clipped);
    const limit = 400;
    // Slice a small window first so a multi-megabyte log never becomes a huge array.
    const chars = Array.from(live ? source.slice(-2 * limit - 2) : source.slice(0, 2 * limit + 2));
    const long = chars.length > limit;
    const preview = long && !expanded;
    const visible = preview ? (live ? chars.slice(-limit) : chars.slice(0, limit)).join('') : source;
    return {source, visible, body, hasAnswer: Boolean(answer), notices, live, partial, long, preview, limit};
  };

  function verdict(value) {
    return ({rechecked:'已复验通过', not_applicable:'讨论正文待主控判断', passed:'复验命令通过', failed:'验收失败', artifacts_checked:'产物已核验', skipped:'未执行验收', not_requested:'未配置验收'})[value] || '未记录';
  }

  function selfTestVerdict(value) {
    return ({passed:'通过', failed:'未通过', skipped:'已跳过', missing:'未提供', invalid:'格式无效'})[value] || '格式无效';
  }

  function text(value) {
    return value == null ? '' : String(value).trim();
  }

  function items(value) {
    return Array.isArray(value) ? value.map(text).filter(Boolean) : [];
  }

  function el(tag, value, styles) {
    const node = document.createElement(tag);
    if (value != null) node.textContent = String(value);
    if (styles) Object.assign(node.style, styles);
    return node;
  }

  const rowStyle = {
    overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'normal',
    overflowWrap: 'anywhere', lineHeight: '1.45', marginTop: '2px'
  };
  const wrapStyle = {
    whiteSpace: 'pre-wrap', overflowWrap: 'anywhere', wordBreak: 'break-word',
    lineHeight: '1.45', marginTop: '3px', display: '-webkit-box',
    WebkitBoxOrient: 'vertical', WebkitLineClamp: 'unset', overflow: 'hidden'
  };
  const labelStyle = { color: '#6b7280', fontSize: '11px', marginTop: '6px' };

  function list(parent, values, limit) {
    values.slice(0, limit || 6).forEach(function (value) {
      parent.appendChild(el('div', '· ' + value, rowStyle));
    });
    if (values.length > (limit || 6)) {
      parent.appendChild(el('div', '…另有 ' + (values.length - (limit || 6)) + ' 项', labelStyle));
    }
  }

  function section(host, title) {
    const box = el('section', null, { marginTop: '9px' });
    box.appendChild(el('div', title, { fontWeight: '600', color: '#374151', marginBottom: '3px' }));
    host.appendChild(box);
    return box;
  }

  function fold(host, title) {
    const root = el('details', null, { marginTop: '9px', borderTop: '1px solid #e5e7eb', paddingTop: '6px' });
    root.appendChild(el('summary', title, { cursor: 'pointer', fontWeight: '600', color: '#374151', outline: 'none' }));
    const body = el('div', null, { marginTop: '5px', maxHeight: '300px', overflowY: 'auto', overflowX: 'hidden' });
    root.appendChild(body);
    host.appendChild(root);
    return body;
  }

  window.renderDelivery = function (host, node) {
    host.replaceChildren();
    host.hidden = true;
    node = node && typeof node === 'object' ? node : {};
    const handoff = node.handoff && typeof node.handoff === 'object' ? node.handoff : {};
    const workspace = node.workspace && typeof node.workspace === 'object' ? node.workspace : {};
    const summary = text(handoff.summary);
    const verification = text(handoff.verification);
    const selfTest = handoff.self_test && typeof handoff.self_test === 'object' &&
      !Array.isArray(handoff.self_test) ? handoff.self_test : null;
    const selfTestStatus = selfTest ? text(selfTest.status) : '';
    const selfTestDetail = selfTest && typeof selfTest.detail === 'string' ? selfTest.detail.trim() : '';
    const changed = items(handoff.changed_files);
    const risks = items(handoff.open_risks);
    const inputs = Array.isArray(node.inputs) ? node.inputs.filter(function (item) {
      return item && typeof item === 'object';
    }) : [];
    const mode = text(workspace.mode);
    const base = text(workspace.base_sha);
    const path = text(workspace.path);
    const workspaceChanged = items(workspace.changed_files);
    if (!node.delivery && !summary && !verification && !selfTest && !changed.length && !risks.length && !inputs.length &&
        !mode && !base && !path && !workspaceChanged.length) return;

    host.hidden = false;
    Object.assign(host.style, {
      boxSizing: 'border-box', width: '100%', maxWidth: '100%', padding: '8px',
      background: '#fff', color: '#111827', font: '12px/1.4 -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif',
      overflow: 'hidden'
    });
    const delivery = node.delivery;
    if (delivery) {
      const types = {discussion:'方案讨论',code:'代码开发',document:'文档修改',bugfix:'缺陷修复',prototype:'原型开发'};
      const levels = {low:'低风险', medium:'中风险', high:'高风险'};
      const box = section(host, types[delivery.task_type] + ' · ' + levels[delivery.risk_level]);
      box.appendChild(el('div', '主控终验建议', labelStyle));
      box.appendChild(el('div', delivery.review, {whiteSpace:'pre-wrap'}));
      const fields = {implementation:'实现', tests:'测试', locations:'位置', edits:'调整', cause:'根因', fix:'修复', regression:'回归', pages:'页面', interactions:'交互'};
      for (const [k,v] of Object.entries(delivery.reported || {})) {
        box.appendChild(el('div', (fields[k] || k) + '（执行方报告）', labelStyle));
        box.appendChild(el('div', v, {whiteSpace:'pre-wrap'}));
      }
      if (delivery.answer) {
        const jump = el('button', delivery.truncated ? '查看讨论正文（已截断）' : '查看讨论正文', {marginTop:'8px'});
        jump.type = 'button';
        jump.className = 'button small';
        jump.setAttribute('aria-controls', 'logContent');
        box.appendChild(jump);
      }
      const evidence = delivery.evidence;
      if (evidence) {
        const body = fold(host, evidence.truncated ? '本轮差异（部分缺失，需核对原件）' : '本轮差异');
        const states = {added:'新增', modified:'修改', deleted:'删除', unchanged:'未变化', binary:'二进制', too_large:'过大', rejected:'路径受限', missing:'缺失', unreadable:'不可读'};
        for (const f of evidence.files) body.appendChild(el('div', f.path + ' · ' + (states[f.status] || f.status), labelStyle));
        if (evidence.diff) body.appendChild(el('pre', evidence.diff, {whiteSpace:'pre-wrap',fontSize:'11px'}));
      }
      if (Number.isInteger(delivery.verify_exit_code)) box.appendChild(el('div', '复验退出码 ' + delivery.verify_exit_code, labelStyle));
    }
    if (summary || verification) {
      const box = section(host, '成果摘要');
      if (summary) box.appendChild(el('div', summary, wrapStyle));
      if (verification) {
        box.appendChild(el('div', 'Mesh 独立核验', labelStyle));
        box.appendChild(el('div', window.verdictLabel?.(node) || verdict(verification), wrapStyle));
      }
    }
    if (selfTest) {
      const box = section(host, '执行方自测');
      box.appendChild(el('div', selfTestVerdict(selfTestStatus), wrapStyle));
      if (selfTestDetail) box.appendChild(el('div', selfTestDetail, wrapStyle));
    }
    if (changed.length) list(section(host, '变更文件（' + changed.length + '）'), changed);
    if (risks.length) list(section(host, '风险（' + risks.length + '）'), risks, 4);
    if (inputs.length) {
      const body = fold(host, '上游交接（' + inputs.length + '）');
      inputs.forEach(function (input, index) {
        const item = el('div', null, { padding: '5px 0', borderTop: index ? '1px solid #f0f1f3' : 'none' });
        item.appendChild(el('div', text(input.label) || '上游 ' + (index + 1), { fontWeight: '600' }));
        if (text(input.run_id)) item.appendChild(el('div', text(input.run_id), Object.assign({}, rowStyle, { color: '#6b7280', fontFamily: 'monospace' })));
        if (text(input.summary)) item.appendChild(el('div', text(input.summary), wrapStyle));
        if (items(input.open_risks).length) list(item,items(input.open_risks));
        const inputChanged = items(input.changed_files);
        if (inputChanged.length) {
          item.appendChild(el('div', '变更文件（' + inputChanged.length + '）', labelStyle));
          list(item, inputChanged, 3);
        }
        if (text(input.verification)) {
          item.appendChild(el('div', 'Mesh 独立核验', labelStyle));
          item.appendChild(el('div', verdict(input.verification), wrapStyle));
        }
        body.appendChild(item);
      });
    }
    if (mode || base || path || workspaceChanged.length) {
      const modeName = mode === 'isolated' ? '隔离副本' : mode === 'integration' ? '集成工作区' : mode;
      const body = fold(host, '工作区' + (modeName ? ' · ' + modeName : ''));
      if (base) body.appendChild(el('div', '基线 ' + base.slice(0, 12), Object.assign({}, rowStyle, { fontFamily: 'monospace' })));
      if (path) {
        body.appendChild(el('div', '副本路径', labelStyle));
        body.appendChild(el('div', path, Object.assign({}, wrapStyle, { WebkitLineClamp: 'unset' })));
      }
      if (workspaceChanged.length) {
        body.appendChild(el('div', '变更文件（' + workspaceChanged.length + '）', labelStyle));
        list(body, workspaceChanged, 5);
      }
    }
  };
})();
