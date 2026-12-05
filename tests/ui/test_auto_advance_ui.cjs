// Regression: completing an ear tag advances to the next visible ear tag.
// Run with: node tests/ui/test_auto_advance_ui.cjs
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const root=path.resolve(__dirname,'../..');
const html=fs.readFileSync(path.join(root,'frontend/index.html'),'utf8');
const nodes=new Map([...html.matchAll(/\bid="([^"]+)"/g)].map(m=>[m[1],{
  value:'',textContent:'',innerHTML:'',checked:false,disabled:false
}]));
const state={toast:''};
const context=vm.createContext({
  document:{getElementById:id=>nodes.get(id),querySelector:()=>null,querySelectorAll:()=>[]},
  localStorage:{getItem:()=>null,setItem:()=>{}},
  testState:state
});
const source=fs.readFileSync(path.join(root,'frontend/js/app.js'),'utf8').replace(/init\(\);\s*$/,'');
vm.runInContext(source,context);
const run=code=>vm.runInContext(code,context);

function installFixture(options={}){
  run(`
    data={source:'test',captures:[
      {id:'1a',pig_id:'1',sensor:'A',decision:{status:'keep',reasons:[],note:''}},
      {id:'1b',pig_id:'1',sensor:'A',decision:{status:'pending',reasons:[],note:''}},
      {id:'2a',pig_id:'2',sensor:'A',decision:{status:'pending',reasons:[],note:''}},
      {id:'3a',pig_id:'3',sensor:'A',decision:{status:'pending',reasons:[],note:''}}
    ]};
    currentId='1b';groupId='1';referenceId=null;
    persistDraft=async()=>true;
    loadDraft=()=>{};
    refresh=()=>{};
    toast=text=>{testState.toast=text;};
    saveDecision=async status=>{
      const item=capture();
      item.decision={...item.decision,status};
      return true;
    };
    $('search').value='';$('sensor').value='';$('status').value=${JSON.stringify(options.progress||'')};
    $('autoNext').checked=${options.autoNext!==false};
  `);
}

(async()=>{
  installFixture();
  assert.equal(run(`nextGroupIdAfterCompletion(['1','2','3'],['2','3'],'1')`),'2');
  await run(`decide('keep')`);
  assert.equal(run('groupId'),'2');
  assert.equal(run('currentId'),'2a');
  assert.match(state.toast,/耳标 1 已筛选完毕，已切换到耳标 2/);

  installFixture({progress:'in_progress'});
  run(`data.captures.push(
    {id:'4a',pig_id:'4',sensor:'A',decision:{status:'keep',reasons:[],note:''}},
    {id:'4b',pig_id:'4',sensor:'A',decision:{status:'pending',reasons:[],note:''}}
  )`);
  await run(`decide('keep')`);
  assert.equal(run('groupId'),'4');
  assert.equal(run('currentId'),'4a');

  installFixture();
  run(`data.captures.find(c=>c.id==='1a').decision.status='pending';currentId='1a'`);
  await run(`decide('keep')`);
  assert.equal(run('groupId'),'1');
  assert.equal(run('currentId'),'1b');

  installFixture({autoNext:false});
  await run(`decide('keep')`);
  assert.equal(run('groupId'),'1');
  assert.equal(run('currentId'),'1b');

  installFixture();
  run(`
    data.captures.push({id:'1c',pig_id:'1',sensor:'B',decision:{status:'pending',reasons:[],note:''}});
    $('sensor').value='A';
  `);
  await run(`decide('keep')`);
  assert.equal(run('groupId'),'2');
  assert.equal(run('currentId'),'2a');

  installFixture();
  run(`data.captures.push({id:'1c',pig_id:'1',sensor:'B',decision:{status:'pending',reasons:[],note:''}})`);
  await run(`decide('keep')`);
  assert.equal(run('groupId'),'1');
  assert.equal(run('currentId'),'1c');

  installFixture();
  run(`data.captures=[{id:'1a',pig_id:'1',sensor:'A',decision:{status:'keep',reasons:[],note:''}},{id:'2a',pig_id:'2',sensor:'A',decision:{status:'pending',reasons:[],note:''}}];currentId='1a';groupId='1'`);
  await run(`decide('keep')`);
  assert.equal(run('groupId'),'1');
  assert.equal(run('currentId'),'1a');

  console.log('PASS: complete ear tag advances to next visible ear tag; partial ear tag stays; disabled auto-advance stays; completion respects selected camera');
})().catch(error=>{console.error(error);process.exitCode=1;});
