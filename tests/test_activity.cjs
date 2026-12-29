const test = require("node:test");
const assert = require("node:assert/strict");
const scope = {window:{}};
require("node:vm").runInNewContext(require("node:fs").readFileSync(require.resolve("../web/activity.js"),"utf8"),scope);
const {parseToolActivity: parse, deepseekPreview: preview} = scope.window;
const a = "[DeepSeek] 13:12:07 #1 bash 调用 - · Run syntax checks";
const b = "[DeepSeek] 13:12:09 #2 read 调用 - · 读取文件 · app.js";
test("combine tool events by sequence and keep start order",()=>{
  const row = parse([a,b,b.replace("调用 -","失败 23ms"),a.replace("调用 -","成功 2530ms")].join("\n"),true);
  assert.equal(row.rows.length,2);
  assert.equal(row.rows[1].status,"失败");
  assert.equal(row.rows[0].duration,"2.5 s");
  assert.equal(row.failures,1);
  assert.equal(row.pending,0);
  assert.match(preview(a), /🔍 检查语法/);
});
test("no fabricated result for a missing end or legacy log",()=>{
  assert.equal(parse(a,true).rows[0].status,"待返回");
  assert.equal(parse(a,false).rows[0].status,"无结果");
  const old = parse("[DeepSeek] bash\n[DeepSeek] bash\n[DeepSeek] bash\n[DeepSeek] write",true);
  assert.equal(old.legacy.get("bash"),3);
  assert.equal(old.repeats,0);
  assert.equal(old.rows.length,0);
});
test("repeated tool calls are flagged only with evidence",()=>{
  const line = "[DeepSeek] 13:12:09 #3 bash 成功 300ms · 连续相同 3 次 · 运行测试";
  assert.match(preview(line), /连续相同 3 次/);
  assert.equal(parse(line,false).repeats,1);
  assert.equal(parse([a,b].join("\n"),true).repeats,0);
});
test("chronological action labels describe the task, keep raw summaries for inspection",()=>{
  const examples = [
    ["Run node syntax check on prototype JS files","🔍 检查 JavaScript 语法"],
    ["Start headless Chrome with remote debugging","🌐 启动无头浏览器"],
    ["Load prototype in headless Chrome and inspect errors","🌐 加载原型，检查页面错误"],
    ["Run core/settings/history/admin tests in Chrome","🧪 测试设置及历史记录功能"],
    ["Test trash package restore, controlled restore change, batch, split","🧪 测试回收站恢复流程"],
    ["Retest controlled restore change flow and entry separation","🔄 重新验证受控恢复流程"],
    ["Debug restore draft creation and right rail state","🔧 调试恢复草稿及右侧面板"],
    ["检查用户权限","🔍 检查用户权限"],
    ["Check syntax of Python files","🔍 检查 Python 语法"],
  ];
  for (const [summary,expected] of examples) {
    const line = a.replace("Run syntax checks",summary);
    assert.equal(preview(line),expected);
    assert.equal(parse(line,true).rows[0].summary,summary);
  }
});
test("start sequence works across midnight and for truncated results",()=>{
  const rows = parse([b.replace("13:12:09","00:00:01"),a.replace("13:12:07","23:59:58").replace("调用 -","成功 4300ms")].join("\n"),true).rows;
  assert.equal(rows[0].stamp,"23:59:58");
  assert.equal(rows[1].title,"📖 读取文件 · app.js");
});
test("Kimi native timeline uses local action labels and does not parse raw text as DeepSeek",()=>{
  const labels = [
    "🔍 检查 JavaScript 语法", "🌐 启动无头浏览器", "🌐 加载原型，检查页面错误",
    "🧪 测试设置及历史记录功能", "🧪 测试回收站恢复流程", "🔄 重新验证受控恢复流程",
    "🔧 调试恢复草稿及右侧面板"
  ];
  const log = labels.map((s,i)=>"[Kimi] 12:34:0"+i+" #"+(i+1)+" bash 调用 - · "+s.slice(3)).join("\n");
  const parsed = parse(log+"\n"+a+"\n[Kimi] 12:34:00 #1 bash 未知 20ms · 检查 JavaScript 语法",true,"kimi");
  assert.deepEqual(Array.from(parsed.rows,r=>r.title),labels);
  assert.equal(parsed.rows[0].status,"已返回");
  assert.equal(parsed.rows[0].duration,"20 ms");
  assert.equal(parsed.rows[1].status,"待返回");
  assert.equal(parse(log,false).rows.length,0);
});
