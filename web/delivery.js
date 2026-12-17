(function () {
  'use strict';

  function verdict(value) {
    return ({rechecked:'已复验通过', passed:'验收通过', failed:'验收失败', artifacts_checked:'产物已核验', skipped:'未执行验收', not_requested:'未配置验收'})[value] || '未记录';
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
    if (!summary && !verification && !selfTest && !changed.length && !risks.length && !inputs.length &&
        !mode && !base && !path && !workspaceChanged.length) return;

    host.hidden = false;
    Object.assign(host.style, {
      boxSizing: 'border-box', width: '100%', maxWidth: '100%', padding: '8px',
      background: '#fff', color: '#111827', font: '12px/1.4 -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif',
      overflow: 'hidden'
    });
    if (summary || verification) {
      const box = section(host, '成果摘要');
      if (summary) box.appendChild(el('div', summary, wrapStyle));
      if (verification) {
        box.appendChild(el('div', 'Mesh 独立核验', labelStyle));
        box.appendChild(el('div', verdict(verification), wrapStyle));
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
