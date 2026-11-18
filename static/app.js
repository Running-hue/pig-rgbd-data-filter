'use strict';
const $ = id => document.getElementById(id);
const labels = {pending:'未审',keep:'保留',reject:'淘汰',unsure:'待定'};
const modeLabels = {color:'彩色图',depth:'深度预览',infrared:'红外预览'};
let data, groupId, currentId, referenceId, viewMode='color', draftReasons=[], draftNote='', dirty=false;
let saving=false, noteTimer, toastTimer, exportTimer, angle=0;
let directoryMode='source', directoryState=null, directoryLoading=false;
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const imageURL = (c, kind) => '/api/image?id='+encodeURIComponent(c.id)+'&kind='+kind+'&dataset='+encodeURIComponent(data.dataset_id);
const capture = () => data?.captures.find(c=>c.id===currentId);
function badge(text, cls=''){ return `<span class="badge ${cls}">${esc(text)}</span>`; }
function toast(text){ $('toast').textContent=text; $('toast').hidden=false; clearTimeout(toastTimer); toastTimer=setTimeout(()=>$('toast').hidden=true,3500); }
function error(e){ $('error').textContent=e.message||String(e); $('error').hidden=false; $('saveState').textContent='操作未完成，请查看提示'; }
async function api(path, body){
  const response=await fetch(path,body===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json','X-Review-Token':data.token,'X-Dataset-Id':data.dataset_id||''},body:JSON.stringify(body)});
  const result=await response.json();
  if(!response.ok) throw new Error(result.error||'请求失败');
  return result;
}
function filtered(){
  const query=$('search').value.trim().toLowerCase(), sensor=$('sensor').value, status=$('status').value;
  return data.captures.filter(c=>(!query||c.pig_id.toLowerCase().includes(query))&&(!sensor||c.sensor===sensor)&&(!status||c.decision.status===status));
}
function groups(){ return [...new Set(filtered().map(c=>c.pig_id))].sort((a,b)=>a.localeCompare(b, 'zh-CN',{numeric:true})); }
function groupCaptures(){ return filtered().filter(c=>c.pig_id===groupId); }
function allCounts(){
  const counts={pending:0,keep:0,reject:0,unsure:0};
  data.captures.forEach(c=>counts[c.decision.status]++);
  return counts;
}
function stats(){
  const rows=data.captures.filter(c=>!$('sensor').value||c.sensor===$('sensor').value);
  const counts={pending:0,keep:0,reject:0,unsure:0};
  rows.forEach(c=>counts[c.decision.status]++);
  $('stats').innerHTML=Object.entries(counts).map(([s,n])=>`<div class="stat ${s}"><strong>${n}</strong><span>${labels[s]}</span></div>`).join('');
  const done=rows.length-counts.pending;
  $('progressBar').style.width=(rows.length?100*done/rows.length:0)+'%';
  $('progressText').textContent=`${$('sensor').value||'全部相机'}：已审 ${done} / ${rows.length} 次（含待定）`;
  return counts;
}
function renderGroups(){
  const ids=groups(), all=filtered();
  const total=new Set(data.captures.filter(c=>!$('sensor').value||c.sensor===$('sensor').value).map(c=>c.pig_id)).size;
  $('groupCount').textContent=ids.length+' / '+total+' 头';
  $('groups').innerHTML=ids.map(id=>{
    const cs=all.filter(c=>c.pig_id===id), done=cs.filter(c=>c.decision.status!=='pending').length;
    return `<button class="pig-row ${id===groupId?'active':''}" data-pig="${esc(id)}"><span><b>猪 ${esc(id)}</b><small>${[...new Set(cs.map(c=>c.sensor))].map(esc).join(' · ')}</small></span><span class="count">${done}/${cs.length} 已审</span></button>`;
  }).join('');
  $('prevGroup').disabled=ids.indexOf(groupId)<=0;
  $('nextGroup').disabled=!ids.length||ids.indexOf(groupId)>=ids.length-1;
}
function renderGallery(){
  const cs=groupCaptures();
  $('gallery').innerHTML=cs.map(c=>`<article tabindex="0" role="button" aria-label="查看 ${esc(c.id)}" class="capture-card ${c.id===currentId?'active':''}" data-capture="${esc(c.id)}">
    ${c.media[viewMode]?`<img class="thumb" src="${imageURL(c,viewMode)}" loading="lazy" alt="${esc(c.sensor)} ${modeLabels[viewMode]}">`:'<div class="missing">该预览缺失</div>'}
    <div class="card-body"><div class="card-heading"><b>${esc(c.sensor)}</b>${badge(labels[c.decision.status],c.decision.status)}</div><div class="card-time">${esc(c.capture_id)}</div><div class="card-foot"><span>${c.forced?badge('强制（无正常拍摄）','forced'):''}</span><button class="ref-button" data-reference="${esc(c.id)}">${referenceId===c.id?'已设为参考':'设为参考'}</button></div></div></article>`).join('');
  $('pigTitle').textContent=groupId?'猪 '+groupId:data.source?'没有符合条件的数据':'选择数据目录开始筛选';
  const counts={}; cs.forEach(c=>counts[c.sensor]=(counts[c.sensor]||0)+1);
  $('groupMeta').textContent=cs.length?`${cs.length} 次待筛选拍摄 · `+Object.entries(counts).map(([k,v])=>`${k} ${v} 次`).join(' / '):'';
  $('empty').hidden=cs.length>0;
}
function loadDraft(){
  const c=capture();
  draftReasons=c?[...c.decision.reasons]:[]; draftNote=c?c.decision.note:''; dirty=false;
}
function renderReasons(){
  $('reasons').innerHTML=data.reasons.map((r,i)=>`<button class="reason ${draftReasons.includes(r)?'selected':''}" aria-pressed="${draftReasons.includes(r)}" data-reason="${i}">${esc(r)}</button>`).join('');
}
function renderComparison(){
  const c=capture(), ref=data.captures.find(c=>c.id===referenceId);
  const show=c&&ref&&c.id!==ref.id&&c.pig_id===ref.pig_id;
  $('comparison').hidden=!show;
  $('previews').hidden=!!show;
  $('compareMode').textContent=modeLabels[viewMode];
  if(show){
    for(const [id,item] of [['compareCurrent',c],['compareRef',ref]]){
      if(item.media[viewMode]){ $(id).src=imageURL(item,viewMode); $(id).hidden=false; }
      else{ $(id).removeAttribute('src'); $(id).hidden=true; }
    }
    $('refCaption').textContent=`参考：${ref.sensor} / ${ref.capture_id} · ${labels[ref.decision.status]}${ref.media[viewMode]?'':'（预览缺失）'}`;
  }
}
function metric(v,suffix=''){return typeof v==='number'?v.toFixed(v<10?1:0)+suffix:'未提供';}
function renderDetail(){
  const c=capture(); $('detail').hidden=!c; $('decisionPanel').hidden=!c; if(!c)return;
  $('captureTitle').textContent=c.id;
  $('captureIndex').textContent=`${groupCaptures().findIndex(x=>x.id===c.id)+1} / ${groupCaptures().length} · ${c.file_count} 个文件`;
  $('badges').innerHTML=badge(labels[c.decision.status],c.decision.status)+(c.forced?badge('强制（无正常拍摄）','forced'):'')+badge(c.passed===true?'设备判定：通过':c.passed===false?'设备判定：未通过':'设备判定：未知')+(referenceId===c.id?badge('参考拍摄','keep'):'');
  $('previews').innerHTML=Object.entries(modeLabels).map(([kind,label])=>`<figure class="preview">${c.media[kind]?`<button data-zoom="${kind}" aria-label="放大${label}"><img src="${imageURL(c,kind)}" alt="${esc(label)}"></button>`:'<div class="missing">预览缺失</div>'}<figcaption>${label} <span>↗</span></figcaption></figure>`).join('');
  const q=c.quality, ratio=typeof q.valid_depth_ratio==='number'?(q.valid_depth_ratio*100).toFixed(1)+'%':'未提供';
  $('captureTitle').title=c.id;
  $('machineInfo').textContent=`有效深度 ${ratio} · 清晰度 ${metric(q.sharpness)} · 运动 ${metric(q.motion_mm,' mm')} · 距离 ${metric(q.distance_mm,' mm')}`;
  $('currentStatus').innerHTML=badge(labels[c.decision.status],c.decision.status);
  document.querySelectorAll('[data-decision]').forEach(b=>b.classList.toggle('chosen',b.dataset.decision===c.decision.status));
  $('note').value=draftNote; renderReasons(); renderComparison();
}
function refresh(){stats();renderGroups();renderGallery();renderDetail();}
function markDirty(){dirty=true; $('saveState').textContent='正在保存…'; clearTimeout(noteTimer); noteTimer=setTimeout(()=>persistDraft().catch(error),650);}
async function saveDecision(status){
  clearTimeout(noteTimer);
  const c=capture(); if(!c)return;
  if(status==='reject'&&!draftReasons.length&&!draftNote.trim()){
    toast('请先选择右侧淘汰原因，或填写备注，再点淘汰。');return false;
  }
  if(saving) return false;
  saving=true;
  const sentReasons=[...draftReasons],sentNote=draftNote;
  $('saveState').textContent='正在保存…';
  try{
    c.decision=await api('/api/decision',{id:c.id,status,reasons:sentReasons,note:sentNote});
    dirty=JSON.stringify(sentReasons)!==JSON.stringify(draftReasons)||sentNote!==draftNote;
    $('saveState').textContent=dirty?'正在保存…':'✓ 进度已保存'; $('error').hidden=true;stats();renderGroups();
    return true;
  }finally{saving=false;if(dirty) {clearTimeout(noteTimer);noteTimer=setTimeout(()=>persistDraft().catch(error),800);}}
}
async function persistDraft(){
  clearTimeout(noteTimer);
  while(saving) await new Promise(resolve=>setTimeout(resolve,40));
  if(dirty&&capture())return await saveDecision(capture().decision.status);
  return true;
}
async function selectCapture(id){
  if(!await persistDraft())return;
  currentId=id;loadDraft();renderGallery();renderDetail();
  document.querySelector('.capture-card.active')?.scrollIntoView({block:'nearest',inline:'nearest'});
}
async function selectGroup(id){
  if(!await persistDraft())return;
  groupId=id;referenceId=null;currentId=groupCaptures()[0]?.id;loadDraft();refresh();
}
async function changeFilters(){
  if(!await persistDraft())return;
  const ids=groups(); if(!ids.includes(groupId)){groupId=ids[0];referenceId=null;}
  if(!groupCaptures().some(c=>c.id===currentId))currentId=groupCaptures()[0]?.id;
  loadDraft();refresh();
}
async function decide(status){
  if(!await persistDraft())return;
  const list=groupCaptures(), index=list.findIndex(c=>c.id===currentId);
  if(!await saveDecision(status))return;
  toast('已'+labels[status]);
  if($('autoNext').checked&&status!=='pending'&&index<list.length-1){
    currentId=list[index+1].id;
  }
  if(!groupCaptures().some(c=>c.id===currentId)){
    const ids=groups();if(!ids.includes(groupId)){groupId=ids[0];referenceId=null;}currentId=groupCaptures()[0]?.id;
  }
  loadDraft();refresh();
}
function openZoom(src,title){ angle=0;$('zoomImg').style.transform='';$('zoomImg').classList.remove('quarter-turn');$('zoomImg').src=src;$('zoomTitle').textContent=title;$('zoom').showModal(); }
async function exportOpen(){
  if(!await persistDraft())return;
  if(!data.source){await openDirectory('source');return;}
  const counts=allCounts();
  $('exportSummary').innerHTML=Object.entries(counts).map(([s,n])=>`<div class="stat ${s}"><strong>${n}</strong><span>${labels[s]}</span></div>`).join('')+(data.deduplication.hidden_forced_captures?`<div class="stat"><strong>${data.deduplication.hidden_forced_captures}</strong><span>自动跳过</span></div>`:'');
  $('exportPath').textContent=data.output;
  $('exportDialog').showModal();
  await pollExport();
}
async function pollExport(){
  clearTimeout(exportTimer);
  const job=await api('/api/export');
  const running=job?.status==='running';
  $('exportStart').disabled=running; $('copyRejected').disabled=running;
  if(!job)return;
  if(running){$('exportProgress').textContent=`正在复制并校验 ${job.done} / ${job.total} 个文件\n${job.current}\n请保持程序终端开启。`;exportTimer=setTimeout(()=>pollExport().catch(error),700);}
  else if(job.status==='complete'){$('exportProgress').textContent=`✓ 导出完成，文件已校验\n${job.path}\n修改筛选结论后，请重新导出并使用最新结果。`;$('exportStart').textContent='再次导出新快照';}
  else if(job.status==='failed'){$('exportProgress').textContent=`导出未完成：${job.error}\n临时目录：${job.path||'尚未创建'}\n该目录不是有效的完成结果。`;$('exportStart').textContent='重新导出';}
}
function bind(){
  for (const [id, mode] of [['chooseSource','source'],['chooseOutput','output'],['exportChooseOutput','output']]){
    $(id).addEventListener('click', event=>{event.preventDefault();event.stopPropagation();openDirectory(mode).catch(error);});
  }
  $('directoryClose').onclick=()=>$('directoryDialog').close();
  $('directoryUp').onclick=()=>browseDirectory(directoryState?.parent).catch(directoryError);
  $('directoryHome').onclick=()=>browseDirectory(null).catch(directoryError);
  $('directoryGo').onclick=()=>browseDirectory($('directoryPath').value).catch(directoryError);
  $('directoryPath').onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();browseDirectory($('directoryPath').value).catch(directoryError);}};
  $('directoryList').onclick=e=>{const b=e.target.closest('[data-directory]');if(b)browseDirectory(b.dataset.directory).catch(directoryError);};
  $('directoryUse').onclick=()=>useDirectory().catch(directoryError);
  $('directoryDialog').addEventListener('cancel',e=>{if(directoryLoading)e.preventDefault();});
  $('error').onclick=()=>$('error').hidden=true;
  $('machineDetails').onclick=()=>{
    const c=capture();if(!c)return;
    const q=c.quality, texts=[...c.warnings,...c.machine_reasons,...c.machine_warnings,...c.reason_codes];
    $('machineBody').innerHTML=`<p>${esc(c.id)}</p><dl><dt>强制拍摄</dt><dd>${c.forced?'是':'否'}</dd><dt>设备判定</dt><dd>${c.passed===true?'通过':c.passed===false?'未通过':'未知'}</dd><dt>有效深度</dt><dd>${typeof q.valid_depth_ratio==='number'?(q.valid_depth_ratio*100).toFixed(1)+'%':'未知'}</dd><dt>清晰度</dt><dd>${esc(metric(q.sharpness))}</dd><dt>运动 / 距离</dt><dd>${esc(metric(q.motion_mm,' mm'))} / ${esc(metric(q.distance_mm,' mm'))}</dd><dt>分割方法</dt><dd>${esc(q.segmentation_method||'未提供')}</dd><dt>文件数量</dt><dd>${c.file_count}</dd></dl><p class="machine-warning">${texts.map(esc).join(' · ')||'没有设备提示'}</p><p>设备记录仅供参考。固定引导框指标不等同于猪体区域的真实质量。</p>`;
    $('machineDialog').showModal();
  };
  $('machineClose').onclick=()=>$('machineDialog').close();
  for(const id of ['search','sensor','status'])$(id).addEventListener(id==='search'?'input':'change',()=>changeFilters().catch(error));
  $('groups').addEventListener('click',e=>{const b=e.target.closest('[data-pig]');if(b)selectGroup(b.dataset.pig).catch(error);});
  for(const [id,delta] of [['prevGroup',-1],['nextGroup',1]])$(id).onclick=()=>{const ids=groups(),next=ids[ids.indexOf(groupId)+delta];if(next)selectGroup(next).catch(error);};
  $('gallery').addEventListener('click',e=>{
    const ref=e.target.closest('[data-reference]');
    if(ref){referenceId=referenceId===ref.dataset.reference?null:ref.dataset.reference;renderGallery();renderComparison();return;}
    const card=e.target.closest('[data-capture]');if(card)selectCapture(card.dataset.capture).catch(error);
  });
  $('gallery').addEventListener('keydown',e=>{if((e.key==='Enter'||e.key===' ')&&e.target.matches('[data-capture]')){e.preventDefault();selectCapture(e.target.dataset.capture).catch(error);}});
  $('viewModes').onclick=e=>{const b=e.target.closest('[data-mode]');if(!b)return;viewMode=b.dataset.mode;document.querySelectorAll('[data-mode]').forEach(x=>x.classList.toggle('active',x===b));renderGallery();renderComparison();};
  $('clearRef').onclick=()=>{referenceId=null;renderGallery();renderComparison();};
  $('previews').onclick=e=>{const b=e.target.closest('[data-zoom]');if(b)openZoom(imageURL(capture(),b.dataset.zoom),modeLabels[b.dataset.zoom]+' · '+capture().capture_id);};
  $('compareCurrent').onclick=()=>openZoom($('compareCurrent').src,'当前拍摄');
  $('compareRef').onclick=()=>openZoom($('compareRef').src,'参考拍摄');
  $('zoomClose').onclick=()=>$('zoom').close();
  for(const [id,delta] of [['rotateLeft',-90],['rotateRight',90]])$(id).onclick=()=>{angle+=delta;$('zoomImg').style.transform=`rotate(${angle}deg)`;$('zoomImg').classList.toggle('quarter-turn',Math.abs(angle%180)===90);};
  document.querySelectorAll('[data-decision]').forEach(b=>b.onclick=()=>decide(b.dataset.decision).catch(error));
  $('reasons').onclick=e=>{const b=e.target.closest('[data-reason]');if(!b)return;const r=data.reasons[Number(b.dataset.reason)];draftReasons=draftReasons.includes(r)?draftReasons.filter(x=>x!==r):[...draftReasons,r];renderReasons();markDirty();};
  $('note').oninput=()=>{draftNote=$('note').value;markDirty();};
  $('saveNote').onclick=()=>persistDraft().then(result=>{if(result)toast('原因与备注已保存');}).catch(error);
  $('exportOpen').onclick=()=>exportOpen().catch(error);
  $('exportClose').onclick=()=>$('exportDialog').close();
  $('exportStart').onclick=async()=>{try{if(!await persistDraft())return;$('exportStart').disabled=true;await api('/api/export',{copy_rejected:$('copyRejected').checked});await pollExport();}catch(e){$('exportStart').disabled=false;error(e);}};
  document.addEventListener('keydown',e=>{
    if(e.target.closest('input,textarea,select,button')||document.querySelector('dialog[open]')||e.metaKey||e.ctrlKey||e.altKey)return;
    if(['1','2','3'].includes(e.key)&&capture()){e.preventDefault();decide({'1':'keep','2':'reject','3':'unsure'}[e.key]).catch(error);}
    if(e.key==='ArrowLeft'||e.key==='ArrowRight'){const cs=groupCaptures(),next=cs[cs.findIndex(c=>c.id===currentId)+(e.key==='ArrowLeft'?-1:1)];if(next){e.preventDefault();selectCapture(next.id).catch(error);}}
  });
  window.addEventListener('beforeunload',e=>{if(dirty||saving){e.preventDefault();e.returnValue='';}});
}
function installData(next, reset=true){
  data=next;
  $('sourcePath').textContent=data.source||'尚未选择';$('sourcePath').title=data.source||'尚未选择';
  $('outputPath').textContent=data.output;$('outputPath').title=data.output;$('exportPath').textContent=data.output;
  $('chooseOutput').disabled=!data.source;
    $('sensorSummary').innerHTML=data.sensors.length?'<table class="sensor-table"><thead><tr><th>相机</th><th>猪只</th><th>待筛选</th></tr></thead><tbody>'+data.sensors.map(s=>`<tr><td><b>${esc(s.sensor)}</b></td><td><strong>${s.pigs}</strong> 头</td><td>${s.captures} 次</td></tr>`).join('')+'</tbody></table><div class="sensor-foot">同耳号优先非强制；无正常拍摄时才显示强制。已自动隐藏 '+data.deduplication.hidden_forced_captures+' 次重复强制拍摄</div>':'<p class="muted">选择数据目录后显示统计</p>';
  if(reset){
    $('search').value='';$('status').value='';
    $('sensor').replaceChildren(new Option('全部相机',''));
    data.sensors.forEach(s=>$('sensor').append(new Option(`${s.sensor} · ${s.pigs}头 / ${s.captures}次`,s.sensor)));
    groupId=groups()[0];currentId=groupCaptures()[0]?.id;referenceId=null;
    loadDraft();$('exportProgress').textContent='';$('exportStart').textContent='开始导出';
  }
  refresh();$('saveState').textContent=data.source?'✓ 进度已保存':'请选择数据目录';
}
function directoryError(e){$('directoryError').textContent=e.message||String(e);}
async function browseDirectory(path){
  if(directoryLoading)return;
  directoryLoading=true;$('directoryUse').disabled=true;$('directoryError').textContent='';
  try{
    const result=await api('/api/directories',{path:path||null});
    directoryState=result;$('directoryPath').value=result.path;$('directorySelected').textContent='当前选择：'+result.path;
    $('directoryUp').disabled=result.parent===result.path;
    $('directoryList').innerHTML=result.directories.length?result.directories.map(d=>`<button class="directory-entry" role="listitem" data-directory="${esc(d.path)}"><span>📁 ${esc(d.name)}</span><span>进入 ›</span></button>`).join(''):'<p class="muted">此目录没有可显示的子文件夹。可以直接使用当前目录。</p>';
  }finally{directoryLoading=false;$('directoryUse').disabled=!directoryState;}
}
async function openDirectory(mode){
  if(mode==='output' && $('exportDialog').open){
    // The export dialog is modal. Temporarily close it so the directory chooser can receive clicks.
    $('exportDialog').close();
  }
  if(!await persistDraft())return;
  if(mode==='output'&&!data.source){toast('请先选择数据目录');return;}
  directoryMode=mode;directoryState=null;
  $('directoryTitle').textContent=mode==='source'?'选择数据目录':'选择导出目录';
  $('directoryHelp').textContent=mode==='source'?'进入包含 itof、双目 的数据根目录后，点击“使用此目录”；也支持单独选择某个相机目录。':'进入保存筛选结果的文件夹后，点击“使用此目录”。结果仍会按每次导出分别存放。';
  $('directoryDialog').showModal();
  try{await browseDirectory(mode==='source'?data.source:data.output);}catch(e){directoryError(e);if(!directoryState)await browseDirectory(null);}
}
async function useDirectory(){
  if(directoryLoading||!directoryState)return;
  if($('directoryPath').value.trim()!==directoryState.path){
    await browseDirectory($('directoryPath').value.trim());
  }
  directoryLoading=true;$('directoryUse').disabled=true;$('directoryClose').disabled=true;
  $('directoryError').textContent=directoryMode==='source'?'正在扫描全部拍摄（包含强制拍摄）…':'正在更新导出目录…';
  try{
    if(!directoryState)return;
    const next=await api(directoryMode==='source'?'/api/source':'/api/output',{path:directoryState.path});
    clearTimeout(exportTimer);installData(next,directoryMode==='source');
    $('directoryDialog').close();$('error').hidden=true;
    toast(directoryMode==='source'?`已载入 ${next.captures.length} 次拍摄`:'导出目录已更新');
  }finally{directoryLoading=false;$('directoryUse').disabled=false;$('directoryClose').disabled=false;}
}
async function init(){
  try{
    const next=await api('/api/data');bind();installData(next);
    if(data.startup_warning)toast(data.startup_warning);
    if(!data.source)await openDirectory('source');
  }catch(e){error(e);$('pigTitle').textContent='加载失败';}
}
init();
