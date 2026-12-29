"use strict";
// Old runs predate structured verifier failures.
window.verifierIssue = function (node) {
  if (node?.status !== "failed") return null;
  if (node.verification_issue) return node.verification_issue;
  if (node.reason === "验收期间声明产物发生变化，需要重新核查" &&
      node.verification === "failed" && node.exit_code === 0 && node.verify_exit_code === 0)
    return {kind:"artifacts_changed"};
  return null;
};
window.verdictLabel = function (node) {
  if (node?.recheck?.mode === "verification") return "主控复验通过";
  if (node?.partial_check) return "部分通过";
  if (window.verifierIssue(node)) return "验收异常";
  if (node?.status === "failed" && node.verify_exit_code != null) return "测试未通过";
  return "";
};
window.initRecheck = function ({ api, toast, refresh }) {
  const host = document.getElementById("recheckPanel");
  let lastKey, serial = 0;
  function add(parent, tag, text, cls) {
    const item = document.createElement(tag);
    if (cls) item.className = cls;
    if (text) item.textContent = text;
    parent.appendChild(item);
    return item;
  }
  function button(parent, text, fn) {
    const b = add(parent, "button", text, "button small");
    b.type = "button";
    b.onclick = fn;
    return b;
  }

  return function render(node, current) {
    const record = node.recheck;
    const missing = node.artifact_check?.missing || [];
    const key = JSON.stringify([node.session_id,node.canvas_id,node.node_id,node.run_id,
      node.status,current,record?.confirmed_at,node.partial_check?.at,node.resolution?.resolved]);
    if (lastKey === key) return;
    lastKey = key;
    const ticket = ++serial;
    host.replaceChildren();
    host.hidden = true;
    if (record) {
      host.hidden = false;
      host.className = "recheck-ok";
      add(host,"strong",record.mode==="verification" ? "主控复验通过 · 未重跑原任务" : "已复验通过 · 未重跑原任务");
      for (const [old, actual] of Object.entries(record.paths)) add(host, "div", old+" → "+actual);
      add(host,"div","复验节点 · "+record.evidence.label);
      add(host,"div",record.reason);
      const details = add(host,"details");
      add(details,"summary","查看原失败和复验记录");
      add(details,"div",record.original.reason);
      if (record.original.verify_cmd) add(details,"div","原命令 · "+record.original.verify_cmd);
      if (record.original.partial_check) add(details,"div","此前部分通过 · "+record.original.partial_check.reason);
      add(details,"div",record.evidence.node_id+" / "+record.evidence.run_id);
      add(details,"div",record.evidence.command);
      add(details,"div","确认时间 · "+new Date(record.confirmed_at).toLocaleString());
      return;
    }
    const issue = window.verifierIssue(node);
    if (issue) {
      host.hidden = false;
      host.className = "";
      add(host,"strong",node.partial_check ? "部分通过 · 仍需复验" : "验收异常 · 先核查验收命令");
      if (node.partial_check) add(host,"div",node.partial_check.reason);
      add(host,"div",issue.kind === "artifacts_changed"
        ? "检查生成脚本和并发写入。生成文件请放在执行阶段，复验只读取已有文件。"
        : "请检查复验工具、路径和超时设置。");
      for (const [file,hash] of Object.entries(issue.changes || {})) {
        const line=add(host,"div",file+" · "+(hash.before?.slice(0,10)||"缺失")+" → "+(hash.after?.slice(0,10)||"缺失"));
        line.title="SHA-256 "+(hash.before||"缺失")+" → "+(hash.after||"缺失");
      }
    }
    if (!current || node.status !== "failed" || node.exit_code !== 0 ||
        !node.run_id || node.workspace_mode !== "shared" || node.require_review || node.decision ||
        node.artifact_check?.unchanged?.length || (issue
          ? (!node.artifacts?.length || node.proof_for || node.resolution?.resolved)
          : (!missing.length || node.verify_exit_code != null))) return;
    host.hidden = false;
    host.className = "";
    const url = "/api/nodes/"+[node.session_id,node.canvas_id,node.node_id].map(encodeURIComponent).join("/")+"/recheck";
    const request = data => api(url, {method:"POST", headers:{"X-CLI-Mesh-Review":"1"},
      body:JSON.stringify({run_id:node.run_id,...data})});
    if (issue) add(host,"div","请主控用 recheck_artifacts 的 verify 提交新只读命令，再核对复验记录。");
    else add(host,"strong","核对产物路径");
    const area = add(host,"div");
    const retry = button(host,issue ? "查找独立复验记录" : "重新查找",load);
    async function load() {
      retry.disabled = true;
      area.textContent = issue ? "正在核对复验记录…" : "正在工作目录查找同名文件…";
      try {
        const info = await request({action:"preview"});
        if (ticket !== serial) return;
        area.replaceChildren();
        for (const [old, files] of Object.entries(info.candidates)) {
          add(area,"div","声明 · "+old);
          for (const path of files) add(area,"div","找到 · "+path,"found-path");
          if (!files.length) add(area,"div","未找到同名文件");
        }
        if (info.truncated) add(area,"div","部分目录未扫描或结果已截断。");
        if (!info.evidence.length) {
          add(area,"div",issue ? "尚未找到匹配当前文件的成功复验。" : "暂无匹配的成功复验。请在同一画布、同一目录用 Shell 验证内容，成功后单独一行输出实际相对路径。");
          return;
        }
        if (info.verify_cmd) add(area,"div","原验收要求 · "+info.verify_cmd);
        const select = add(area,"select",null,"run-history-select");
        select.setAttribute("aria-label","选择后续复验节点");
        add(select,"option","请选择后续复验节点").value="";
        info.evidence.forEach((e,i) => {
          add(select,"option",e.label+" · "+e.run_id.slice(0,8)).value=String(i);
        });
        const form = add(area,"div");
        select.onchange = () => {
          form.replaceChildren();
          const e = info.evidence[select.value];
          if (!e) return;
          add(form,"div","复验命令 · "+e.command);
          if (e.verify_cmd) add(form,"div","验收命令 · "+e.verify_cmd);
          const fields = [];
          for (const [old, files] of Object.entries(e.paths)) {
            const label = add(form,"label",old+" 对应");
            const field = add(label,"select",null,"run-history-select");
            add(field,"option","请选择实际路径").value="";
            for (const f of files) add(field,"option",f).value=f;
            fields.push([old,field]);
          }
          const reason = add(form,"textarea");
          reason.placeholder = "说明这次复验如何覆盖原验收要求";
          reason.maxLength = 1000;
          const message = add(form,"div");
          const confirm = button(form,issue ? "确认完整复验通过" : "确认路径并关联复验",()=>submit("confirm"));
          const partial = issue && button(form,"记录部分通过",()=>submit("partial"));
          if (issue) reason.placeholder="填写覆盖原要求的依据。部分通过请写明剩余未验项";
          async function submit(action) {
            if (!reason.value.trim() || fields.some(([,f])=>!f.value)) {
              message.textContent = issue ? "请填写复验依据。" : "请选择路径并填写复验依据。";
              return;
            }
            const paths = Object.fromEntries(fields.map(([old,f])=>[old,f.value]));
            confirm.disabled = retry.disabled = select.disabled = true;
            if (partial) partial.disabled = true;
            try {
              await request({action,fingerprint:e.fingerprint,paths,reason:reason.value.trim()});
              toast(action==="partial" ? "已记录部分通过，仍需复验" : "已复验通过，原始记录已保留");
              await refresh();
            } catch (err) { message.textContent=err.message; }
            finally { confirm.disabled = retry.disabled = select.disabled = false; if (partial) partial.disabled=false; }
          }
        };
      } catch (err) { area.textContent=err.message; }
      finally { retry.disabled=false; }
    }
    void load();
  };
};
