// Logs are per attempt. Results may arrive in a different order from starts.
(function () {
  "use strict";
  const event = /^\[(?:DeepSeek|Kimi)\] (\d\d:\d\d:\d\d) #(\d+) ([\w.:-]+) (调用|成功|失败|未知) (-|\d+ms)(?: · 连续相同 (\d+) 次)? · (.+)$/;
  const old = /^\[DeepSeek\] ([\w.:-]+)$/;
  const labels = {bash:"终端", read:"读取", write:"写入", apply_patch:"补丁", edit:"编辑", grep:"搜索", glob:"查找"};

  // Match intent first. A test *in* Chrome isn't a browser launch.
  // The original sanitized description remains available on every row.
  const icons = {todolist:"📋", todowrite:"📋", readfile:"📖", writefile:"📝", strreplacefile:"✏️", searchweb:"🌐", fetchurl:"🌐", read:"📖", write:"📝", edit:"✏️", apply_patch:"🛠️", grep:"🔍", glob:"🔍", ls:"📂", web_search:"🌐"};
  const actions = [
    [/\b(?:debug|diagnose|troubleshoot)\b/i,"🔧","调试"],
    [/\b(?:retest|rerun|recheck|reverify)\b/i,"🔄","重新验证"],
    [/^(?:verify|validate)\b/i,"🔍","验证"],
    [/^(?:inspect|check|ensure|review)\b/i,"🔍","检查"],
    [/\b(?:tests?|testing)\b/i,"🧪","测试"],
    [/^(?:read|print|show|view|open)\b/i,"📖","查看"],
    [/^(?:locate|find|search|index|grep)\b/i,"🔍","查找"],
    [/^list\b/i,"📂","列出"], [/^count\b/i,"📊","统计"],
    [/^back ?up\b/i,"📦","备份"], [/^fix\b/i,"🔧","修复"],
    [/^(?:rewrite|modify|update|upgrade|edit)\b/i,"🛠️","更新"],
    [/^(?:remove|delete)\b/i,"🛠️","移除"], [/^build\b/i,"🛠️","构建"],
    [/^run\b/i,"▶️","运行"]
  ];
  const topics = [
    [/restore.*draft.*(?:right rail|side ?panel)/i,"恢复草稿及右侧面板"],
    [/(?:trash|recycle).*restor/i,"回收站恢复流程"],
    [/controlled restor/i,"受控恢复流程"], [/restore flow/i,"恢复流程"],
    [/settings.*history|history.*settings/i,"设置及历史记录功能"],
    [/shared prefix.*settings/i,"共享前缀与设置权限"],
    [/settings permissions/i,"设置权限"], [/cancel.*deletion/i,"取消删除流程"],
    [/whole.table.*notes/i,"整表注释处理"], [/whole.table/i,"整表转换"],
    [/split boundar/i,"拆分边界"], [/boundary tests/i,"边界条件"],
    [/prototype.*html/i,"原型页面入口"], [/line count|^count lines in/i,"文件行数"],
    [/changed clauses/i,"变更条款"], [/SRS.*lifecycle/i,"文档设置和生命周期条款"],
    [/SRS.*history/i,"节点模型与历史记录条款"], [/SRS.*permission/i,"权限要求"],
    [/long lines/i,"超长代码行"], [/line lengths/i,"代码行长度"],
    [/admin permission/i,"管理员权限用法"], [/review item/i,"评审项处理逻辑"],
    [/old behavior/i,"旧版行为和相关函数"], [/library functions/i,"库函数"],
    [/node menu/i,"节点菜单"], [/batch.*undo/i,"批量操作和撤销逻辑"],
    [/batch.*split/i,"批量操作和拆分逻辑"], [/exact lines/i,"待修改的代码行"],
    [/drawer binding/i,"侧栏绑定逻辑"], [/trash.*UI/i,"回收站界面"],
    [/table.*structure/i,"表格节点结构"], [/fragment children/i,"片段子节点和相邻节点"],
    [/failing test/i,"失败用例位置"], [/smoke tests?/i,"冒烟测试"], [/workbench/i,"工作台功能"],
    [/modified files.*diff/i,"文件改动及差异统计"],
    [/legacy (?:terms?|copy)|technical jargon/i,"旧文案与技术术语"],
    [/cache version/i,"缓存版本"], [/devtools.*port/i,"浏览器调试接口和端口"],
    [/chrome binary/i,"浏览器路径和版本"], [/chrome startup/i,"浏览器启动问题"],
    [/browser availability/i,"浏览器可用性"], [/prototype files/i,"原型文件"],
    [/SRS/,"需求规格说明书"], [/editor\b/i,"编辑器"], [/\bcss\b/i,"样式表"],
    [/tests?\b/i,"测试用例"]
  ];

  function describe({tool,summary:s}) {
    const icon = icons[tool] || "💻";
    if (/[\u3400-\u9fff]/.test(s)) {
      const cn = /^加载原型/.test(s) ? "🌐" : /^构建/.test(s) ? "🛠️" : /重新验证|复测/.test(s) ? "🔄" : /测试/.test(s) ? "🧪" :
        /调试|排查/.test(s) ? "🔧" : /浏览器/.test(s) ? "🌐" : /检查|验证|查找/.test(s) ? "🔍" : icon;
      return cn + " " + s;
    }
    if (tool !== "bash") return icon + " " + (labels[tool] || "调用工具") + " · " + s;
    if (/syntax (?:check|error)|check.*syntax|validate.*syntax/i.test(s)) {
      const lang = /\b(?:js|node|javascript)\b/i.test(s) ? "JavaScript " :
        /\bpython\b/i.test(s) ? "Python " : "";
      return "🔍 检查" + (lang ? " " + lang : "") + "语法";
    }
    if (/^(?:start|launch).*headless/i.test(s)) return "🌐 启动无头浏览器";
    if (/^stop.*(?:chrome|browser)/i.test(s)) return "🌐 关闭浏览器";
    if (/^ensure.*chrome.*stopped/i.test(s)) return "🔍 确认浏览器已关闭";
    const file = s.match(/\b[\w.-]+\.(?:[jt]sx?|html|css|json|py|md|vue|go|rs)\b/i)?.[0];
    if (/^load\b/i.test(s) && (file || /prototype/i.test(s))) {
      return "🌐 加载" + (file ? " " + file : "原型") + (/errors?/i.test(s) ? "，检查页面错误" : "");
    }
    const action = actions.find(([re]) => re.test(s));
    if (!action) return "💻 执行命令 · " + s;
    const [,symbol,verb] = action;
    const topic = topics.find(([re]) => re.test(s))?.[1];
    const identifier = s.match(/\b[a-z][a-z0-9]*[A-Z]\w*\b/)?.[0];
    const target = file ? " " + file : topic || (identifier ? " " + identifier : " · " + s);
    return symbol + " " + (verb === "测试" && target.endsWith("测试") ? "执行" : verb) + target;
  }

  function parse(line) {
    const m = event.exec(line);
    if (!m) return null;
    const [,stamp,id,tool,status,elapsed,repeat,summary] = m;
    const ms = parseInt(elapsed,10);
    const duration = elapsed === "-" ? "" : ms < 1000 ? (ms || "<1") + " ms" :
      ms < 60000 ? (ms / 1000).toFixed(1) + " s" : Math.floor(ms / 60000) + "m " + Math.floor(ms % 60000 / 1000) + "s";
    const kimi = line.startsWith("[Kimi] ");
    const result = kimi && status === "未知" && duration ? "已返回" : status;
    // Keep the full summary in the tooltip, including the original filename.
    const label = kimi ? summary.replace(/^检查评审映射 · SRS-/, "检查映射 · SRS-")
      .replace(/^读取文件 · /, "读取 ").replace(/ 等$/, "…") : summary;
    return {stamp,id,tool,status:result,duration,repeat:Number(repeat || 1),summary,title:describe({tool,summary:label})};
  }

  window.deepseekPreview = function (line) {
    const row = parse(line);
    if (!row) return line;
    const lead = row.repeat >= 3 ? "连续相同 " + row.repeat + " 次" :
      row.status === "失败" ? "工具失败" : "";
    return (lead ? lead + " · " : "") + row.title;
  };

  window.parseToolActivity = function (log, live, cli = "deepseek") {
    const prefix = cli === "kimi" ? "[Kimi] " : "[DeepSeek] ";
    const actions = new Map(), legacy = new Map();
    for (const line of log.split(/\r?\n/)) {
      if (!line.startsWith(prefix)) continue;
      const row = parse(line);
      if (row) {
        actions.set(row.id, row);
      } else {
        const tool = cli === "deepseek" && old.exec(line)?.[1];
        if (tool) legacy.set(tool, (legacy.get(tool) || 0) + 1);
      }
    }
    const rows = Array.from(actions.values()).sort((a,b) => Number(a.id) - Number(b.id));
    let failures = 0, repeats = 0, pending = 0;
    for (const row of rows) {
      if (row.status === "调用") {
        row.status = live ? "待返回" : "无结果";
        pending++;
      }
      if (row.status === "失败") failures++;
      if (row.repeat === 3) repeats++;
    }
    return {rows,legacy,failures,repeats,pending};
  };

  function text(tag, cls, value) {
    const el = document.createElement(tag);
    el.className = cls;
    el.textContent = value;
    return el;
  }

  window.drawToolActivity = function (panel, data, live) {
    const {rows,legacy,failures,repeats,pending} = data;
    const info = [rows.length + " 次调用", failures + " 次工具失败"];
    if (pending) info.push(pending + (live ? " 次待返回" : " 次无结果"));
    if (repeats) info.push(repeats + " 组重复");
    const list = document.createDocumentFragment();
    if (rows.length) {
      list.append(text("li", "activity-count", info.join("  ·  ")));
      for (const row of rows) {
        const entry = text("li", "activity-entry", "");
        const status = text("span", "activity-status", row.status === "成功" ? "✓" : row.status);
        status.dataset.result = row.status;
        status.setAttribute("aria-label", row.status);
        entry.title = [row.tool + " #" + row.id, row.status, row.duration, row.summary].filter(Boolean).join(" · ");
        entry.append(text("time", "", row.stamp), text("span","activity-summary",row.title), status);
        if (row.repeat >= 3) entry.append(text("div","activity-repeat","相同操作已连续调用 " + row.repeat + " 次"));
        list.append(entry);
      }
    }
    if (legacy.size) {
      list.append(text("li","activity-legacy",Array.from(legacy, ([k,n]) => k + " × " + n).join("  ·  ") +
        "\n只有工具名，未匹配到本次调用明细。"));
    }
    panel.replaceChildren(list);
  };
})();
