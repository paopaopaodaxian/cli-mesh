'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const scope = {window:{}};
vm.runInNewContext(fs.readFileSync(require.resolve('../web/recheck.js'),'utf8'),scope);
const {verdictLabel,verifierIssue}=scope.window;
const old = {status:'failed',reason:'验收期间声明产物发生变化，需要重新核查',
  exit_code:0,verify_exit_code:0,verification:'failed'};
test('historical handoff labels are local to each attempt',()=>{
  assert.equal(verdictLabel({...old,cli:'deepseek'}),'验收异常');
  assert.equal(verdictLabel({...old,cli:'kimi',fallback_from:'deepseek'}),'验收异常');
  assert.equal(verdictLabel({cli:'deepseek',status:'done',verification:'passed'}),'');
  assert.equal(verifierIssue({...old,exit_code:2}),null);
  assert.equal(verdictLabel({...old,verify_exit_code:1}),'测试未通过');
});
test('partial evidence is distinct from controller confirmation',()=>{
  const n={status:'failed',verification_issue:{kind:'artifacts_changed'}};
  assert.equal(verdictLabel(n),'验收异常');
  assert.equal(verdictLabel({...n,partial_check:{reason:'界面待验'}}),'部分通过');
  assert.equal(verdictLabel({status:'done',recheck:{mode:'verification'}}),'主控复验通过');
});
