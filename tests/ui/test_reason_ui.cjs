// Regression: deleting a common reason must not re-create its selected label.
// Run with: node tests/ui/test_reason_ui.cjs
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const root = path.resolve(__dirname, '../..');
const reasons = {innerHTML:''};
const context = vm.createContext({document:{getElementById(id){
  assert.equal(id, 'reasons'); return reasons;
}}});
const source = fs.readFileSync(path.join(root, 'frontend/js/app.js'), 'utf8');
assert.match(source, /init\(\);\s*$/);
vm.runInContext(source.replace(/init\(\);\s*$/, ''), context);
const run = code => vm.runInContext(code, context);
run(`data={reasons:['曝光异常','误添加的原因'],custom_reasons:['误添加的原因'],
  captures:[{id:'first',decision:{status:'reject',reasons:['误添加的原因'],note:''}},
            {id:'second',decision:{status:'pending',reasons:[],note:''}}]};
  currentId='first';loadDraft();renderReasons();`);
assert.ok(reasons.innerHTML.includes('误添加的原因'));
assert.match(reasons.innerHTML, /aria-label="误添加的原因" aria-pressed="true"/);
// The deletion API removes the option but preserves saved decisions.
run(`data.reasons=['曝光异常'];data.custom_reasons=[];renderReasons();`);
assert.ok(!reasons.innerHTML.includes('误添加的原因'), 'selected deleted label must disappear immediately');
assert.equal(run('draftReasons.includes("误添加的原因")'), true, 'existing saved reasons remain intact');
run(`currentId='second';loadDraft();renderReasons();currentId='first';loadDraft();renderReasons();`);
assert.ok(!reasons.innerHTML.includes('误添加的原因'), 'switching back must not resurrect the label');
// Reinstalling server data after a refresh reloads the old saved decision.
run(`data=JSON.parse(JSON.stringify(data));loadDraft();renderReasons();`);
assert.ok(!reasons.innerHTML.includes('误添加的原因'), 'refresh must not resurrect a deleted label');
assert.ok(reasons.innerHTML.includes('曝光异常'));
run(`draftReasons=['曝光异常','误添加的原因'];renderReasons();`);
assert.match(reasons.innerHTML, /aria-label="曝光异常" aria-pressed="true"/);
assert.ok(!reasons.innerHTML.includes('误添加的原因'));
// Explicitly adding the same reason again restores a single usable option.
run(`data.reasons.push('误添加的原因');data.custom_reasons.push('误添加的原因');renderReasons();`);
assert.equal((reasons.innerHTML.match(/aria-label="误添加的原因"/g)||[]).length, 1);
console.log('PASS: removed selected reason disappears immediately, stays absent after switching/reload, preserves saved records, and can be re-added');
