'use strict';
const $ = id => document.getElementById(id);
const labels = {pending:'未审',keep:'保留',reject:'淘汰',unsure:'待定'};
const modeLabels = {color:'彩色图',depth:'深度预览',infrared:'红外预览'};
let data, groupId, currentId, referenceId, viewMode='color', draftReasons=[], draftNote='', dirty=false;
let saving=false, noteTimer, toastTimer, exportTimer, angle=0;
let directoryLoading=false;
let selectedPigs=new Set();
let reasonSaving=false, reasonDeleting=false, reasonDetail=null;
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
  const query=$('search').value.trim().toLowerCase(), sensor=$('sensor').value, progress=$('status').value;
  const captures=data.captures.filter(c=>(!query||c.pig_id.toLowerCase().includes(query))&&(!sensor||c.sensor===sensor));
  if(!progress)return captures;
  const pigs=new Map();
  for(const c of captures){
    if(!pigs.has(c.pig_id))pigs.set(c.pig_id,{total:0,done:0});
    const pig=pigs.get(c.pig_id);
    pig.total++;if(c.decision.status!=='pending')pig.done++;
  }
  return captures.filter(c=>{
    const pig=pigs.get(c.pig_id), state=pig.done===pig.total?'completed':pig.done?'in_progress':'not_started';
    return state===progress;
  });
}
function groups(){ return [...new Set(filtered().map(c=>c.pig_id))].sort((a,b)=>a.localeCompare(b, 'zh-CN',{numeric:true})); }
function groupCaptures(){ return filtered().filter(c=>c.pig_id===groupId); }
function allCounts(){
  const counts={pending:0,keep:0,reject:0,unsure:0};
  data.captures.forEach(c=>counts[c.decision.status]++);
  return counts;
}
function sensorLabel(sensor){
  if(/^i?tof/i.test(sensor))return 'iToF';
  if(sensor.startsWith('双目'))return '双目';
  return sensor;
}
function cameraProgress(){
  const sensors=new Map();
  for(const c of data.captures){
    if(!sensors.has(c.sensor))sensors.set(c.sensor,{sensor:c.sensor,pigs:new Map(),total:0,done:0});
    const row=sensors.get(c.sensor), reviewed=c.decision.status!=='pending';
    row.total++;if(reviewed)row.done++;
    row.pigs.set(c.pig_id,(row.pigs.get(c.pig_id)??true)&&reviewed);
  }
  const rank=sensor=>({'iToF':0,'双目':1}[sensorLabel(sensor)]??2);
  return [...sensors.values()].map(row=>({sensor:row.sensor,total:row.total,done:row.done,
    totalPigs:row.pigs.size,donePigs:[...row.pigs.values()].filter(Boolean).length
  })).sort((a,b)=>rank(a.sensor)-rank(b.sensor)||a.sensor.localeCompare(b.sensor,'zh-CN',{numeric:true}));
}
function setFiltersCollapsed(collapsed){
  $('filterPanel').hidden=collapsed;
  $('toggleFilters').textContent=collapsed?'展开筛选':'收起筛选';
  $('toggleFilters').setAttribute('aria-expanded',String(!collapsed));
}
function renderProgress(){
  $('sensorProgress').innerHTML=cameraProgress().map(row=>{
    const text=`${sensorLabel(row.sensor)}：${row.donePigs} / ${row.totalPigs} 头，${row.done} / ${row.total} 条`;
    return `<div class="sensor-progress" title="${esc(row.sensor)}：该相机下同一耳标下的全部待筛选拍摄均已判定，才计为完成；已审条数含待定"><div class="sensor-progress-label">${esc(text)}</div><progress class="sensor-progress-bar" max="${row.total}" value="${row.done}" aria-label="${esc(row.sensor)} 已审拍摄" aria-valuetext="${esc(text)}">${row.done} / ${row.total}</progress></div>`;
  }).join('');
}
function selectionKey(){return 'pig-rgbd-selected-pigs:'+data.source;}
function loadSelection(){
  const ids=[...new Set(data.captures.map(c=>c.pig_id))];
  let saved=null;try{saved=JSON.parse(localStorage.getItem(selectionKey()));}catch{}
  selectedPigs=new Set(Array.isArray(saved)?saved.filter(id=>ids.includes(id)):ids);
}
function saveSelection(){try{localStorage.setItem(selectionKey(),JSON.stringify([...selectedPigs]));}catch{}}
function renderSelection(){
  const ids=groups(), checked=ids.filter(id=>selectedPigs.has(id)).length;
  $('selectAllPigs').checked=ids.length>0&&checked===ids.length;
  $('selectAllPigs').indeterminate=checked>0&&checked<ids.length;
  $('selectAllPigs').disabled=!ids.length;
  $('selectionCount').textContent='已勾选 '+selectedPigs.size+' 头';
}
function setPigSelected(id, checked){
  if(checked)selectedPigs.add(id);else selectedPigs.delete(id);
  saveSelection();renderSelection();
}
function setVisiblePigsSelected(checked){
  for(const id of groups()){if(checked)selectedPigs.add(id);else selectedPigs.delete(id);}
  saveSelection();
  document.querySelectorAll('[data-select-pig]').forEach(input=>input.checked=selectedPigs.has(input.dataset.selectPig));
  renderSelection();
}
function renderGroups(){
  const list=$('groups'), scrollTop=list.scrollTop;
  const ids=groups(), all=data.captures.filter(c=>!$('sensor').value||c.sensor===$('sensor').value);
  const total=new Set(data.captures.filter(c=>!$('sensor').value||c.sensor===$('sensor').value).map(c=>c.pig_id)).size;
  $('groupCount').textContent=ids.length+' / '+total+' 头';
  list.innerHTML=ids.map(id=>{
    const cs=all.filter(c=>c.pig_id===id), counts={pending:0,keep:0,reject:0,unsure:0};
    cs.forEach(c=>counts[c.decision.status]++);
    const done=cs.length-counts.pending, complete=cs.length>0&&done===cs.length;
    const completion=complete?'<span class="pig-completion" title="该耳标在当前相机范围内的全部拍摄均已判定（含待定）">已筛选完毕</span>':'';
    const decisions=['keep','reject','unsure'].filter(status=>counts[status]>0).map(status=>`<span class="pig-decision-count ${status}" title="${labels[status]} ${counts[status]} 条">${labels[status]} ${counts[status]}</span>`).join('');
    return `<div class="pig-row ${id===groupId?'active':''}"><input type="checkbox" class="pig-select" data-select-pig="${esc(id)}" aria-label="勾选耳标 ${esc(id)}" ${selectedPigs.has(id)?'checked':''}><button type="button" class="pig-open" data-pig="${esc(id)}"><span class="pig-identity"><b>耳标 ${esc(id)}</b></span><span class="pig-review-progress">${completion}<span class="count">${done}/${cs.length} 已审</span></span>${decisions?`<span class="pig-decisions">${decisions}</span>`:''}</button></div>`;
  }).join('');
  list.scrollTop=scrollTop;
  const active=list.querySelector('.pig-row.active');
  if(active){
    const row=active.getBoundingClientRect(), top=list.getBoundingClientRect().top+list.clientTop;
    list.scrollTop+=row.top+row.height/2-(top+list.clientHeight/2);
  }
  renderSelection();
  $('prevGroup').disabled=ids.indexOf(groupId)<=0;
  $('nextGroup').disabled=!ids.length||ids.indexOf(groupId)>=ids.length-1;
}
function renderGallery(){
  const cs=groupCaptures(), gallery=$('gallery');
  gallery.innerHTML=cs.map(c=>`<article tabindex="0" role="button" aria-label="查看 ${esc(c.id)}" class="capture-card ${c.id===currentId?'active':''}" data-capture="${esc(c.id)}">
    ${c.media[viewMode]?`<img class="thumb" src="${imageURL(c,viewMode)}" loading="lazy" alt="${esc(c.sensor)} ${modeLabels[viewMode]}">`:'<div class="missing">该预览缺失</div>'}
    <div class="card-body"><div class="card-heading"><b>${esc(c.sensor)}</b>${badge(labels[c.decision.status],c.decision.status)}</div><div class="card-time">${esc(c.capture_id)}</div><div class="card-foot"><span>${c.forced?badge('强制（无正常拍摄）','forced'):''}</span><button class="ref-button" data-reference="${esc(c.id)}">${referenceId===c.id?'已设为参考':'设为参考'}</button></div></div></article>`).join('');
  $('pigTitle').textContent=groupId?'耳标 '+groupId:data.source?'没有符合条件的数据':'选择数据目录开始筛选';
  const counts={}; cs.forEach(c=>counts[c.sensor]=(counts[c.sensor]||0)+1);
  $('groupMeta').textContent=cs.length?`${cs.length} 次待筛选拍摄 · `+Object.entries(counts).map(([k,v])=>`${k} ${v} 次`).join(' / '):'';
  $('empty').hidden=cs.length>0;
  const active=gallery.querySelector('.capture-card.active');
  if(active){
    const card=active.getBoundingClientRect(), left=gallery.getBoundingClientRect().left+gallery.clientLeft;
    gallery.scrollLeft+=card.left+card.width/2-(left+gallery.clientWidth/2);
  }
}
function loadDraft(){
  const c=capture();
  draftReasons=c?[...c.decision.reasons]:[]; draftNote=c?c.decision.note:''; dirty=false;
}
// Saved decisions may contain removed reasons; only the common registry supplies buttons.
function reasonOptions(){return [...new Set(data.reasons)];}
function renderReasons(){
  $('reasons').innerHTML=reasonOptions().map((r,i)=>{
    const custom=(data.custom_reasons||[]).includes(r);
    return `<div class="reason-item ${custom?'custom':''} ${draftReasons.includes(r)?'selected':''}"><button class="reason" aria-label="${esc(r)}" aria-pressed="${draftReasons.includes(r)}" title="${esc(r)}" data-reason="${i}"><span class="reason-text">${esc(r)}</span></button>${custom?`<button class="reason-more" data-reason-details="${i}" aria-label="查看完整原因：${esc(r)}" title="查看全文 / 删除自定义原因">⋯</button>`:''}</div>`;
  }).join('');
}
function toggleReason(reason){
  draftReasons=draftReasons.includes(reason)?draftReasons.filter(r=>r!==reason):[...draftReasons,reason];
  renderReasons();markDirty();
}
function openReasonDetails(reason){
  reasonDetail=reason;
  $('reasonFullText').textContent=reason;
  $('reasonDetailSelect').textContent=draftReasons.includes(reason)?'取消选用':'选用此原因';
  $('reasonDelete').hidden=!(data.custom_reasons||[]).includes(reason);
  $('reasonDetailHint').textContent=(data.custom_reasons||[]).includes(reason)?'自定义原因。删除后标签立即消失，已有图片中的筛选记录仍保留。':'系统预设原因。';
  $('reasonDetailError').textContent='';
  $('reasonDetailsDialog').showModal();
}
async function deleteCustomReason(){
  if(reasonDeleting||!(data.custom_reasons||[]).includes(reasonDetail))return;
  reasonDeleting=true;
  for(const id of ['reasonDelete','reasonDetailSelect','reasonDetailsClose'])$(id).disabled=true;
  $('reasonDetailError').textContent='正在删除…';
  try{
    if(!await persistDraft())throw new Error('当前筛选尚未保存，请先完成保存后再删除');
    const result=await api('/api/reasons/delete',{reason:reasonDetail});
    data.reasons=result.reasons;data.custom_reasons=result.custom_reasons;
    renderReasons();$('reasonDetailsDialog').close();
    toast('已从常用原因列表删除，已有图片的筛选记录仍保留');
  }catch(e){$('reasonDetailError').textContent=e.message||String(e);}
  finally{reasonDeleting=false;for(const id of ['reasonDelete','reasonDetailSelect','reasonDetailsClose'])$(id).disabled=false;}
}
function openReasonDialog(fromNote=false){
  if(!capture())return;
  $('reasonInput').value=fromNote?draftNote.trim():'';
  $('reasonError').textContent='';
  $('reasonDialog').showModal();
  $('reasonInput').focus();
}
async function saveCustomReason(){
  if(reasonSaving)return;
  const reason=$('reasonInput').value.trim();
  if(!reason||[...reason].length>100){$('reasonError').textContent='请输入 1–100 字的自定义原因';return;}
  reasonSaving=true;$('reasonSave').disabled=true;$('reasonClose').disabled=true;
  $('reasonError').textContent='正在保存…';
  try{
    const result=await api('/api/reasons',{reason});
    data.reasons=result.reasons;data.custom_reasons=result.custom_reasons;
    if(!draftReasons.includes(result.reason))draftReasons.push(result.reason);
    renderReasons();markDirty();
    $('reasonDialog').close();
    const index=reasonOptions().indexOf(result.reason);
    $('reasons').querySelector(`[data-reason="${index}"]`)?.scrollIntoView({block:'nearest'});
    toast(result.created?'自定义原因已保存并选中，下次可直接点击':'该原因已存在，已为当前拍摄选中');
  }catch(e){$('reasonError').textContent=e.message||String(e);}
  finally{reasonSaving=false;$('reasonSave').disabled=false;$('reasonClose').disabled=false;}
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
function refresh(){renderProgress();renderGroups();renderGallery();renderDetail();}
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
    $('saveState').textContent=dirty?'正在保存…':'✓ 进度已保存'; $('error').hidden=true;renderProgress();renderGroups();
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
function groupIsComplete(id){
  const sensor=$('sensor').value;
  const captures=data.captures.filter(c=>c.pig_id===id&&(!sensor||c.sensor===sensor));
  return captures.length>0&&captures.every(c=>c.decision.status!=='pending');
}
function nextGroupIdAfterCompletion(orderedIds,remainingIds,currentGroup){
  const currentIndex=orderedIds.indexOf(currentGroup);
  return remainingIds.find(id=>orderedIds.indexOf(id)>currentIndex)||null;
}
async function decide(status){
  if(!await persistDraft())return;
  const previousGroupId=groupId, orderedIds=groups();
  const list=groupCaptures(), index=list.findIndex(c=>c.id===currentId);
  const wasComplete=groupIsComplete(previousGroupId);
  if(!await saveDecision(status))return;
  let message='已'+labels[status], switchedGroup=false;
  if($('autoNext').checked&&status!=='pending'&&!wasComplete&&groupIsComplete(previousGroupId)){
    const nextGroupId=nextGroupIdAfterCompletion(orderedIds,groups(),previousGroupId);
    if(nextGroupId){
      groupId=nextGroupId;referenceId=null;currentId=groupCaptures()[0]?.id;switchedGroup=true;
      message=`耳标 ${previousGroupId} 已筛选完毕，已切换到耳标 ${nextGroupId}`;
    }else{
      message=`已${labels[status]}，耳标 ${previousGroupId} 已筛选完毕`;
    }
  }else if($('autoNext').checked&&status!=='pending'&&index<list.length-1){
    currentId=list[index+1].id;
  }
  toast(message);
  if(!groupCaptures().some(c=>c.id===currentId)){
    const ids=groups();if(!ids.includes(groupId)){groupId=ids[0];referenceId=null;}currentId=groupCaptures()[0]?.id;
  }
  loadDraft();refresh();
}
async function resetPig(){
  if(!await persistDraft())return;
  const pig=groupId;
  if(!pig)return;
  saving=true;$('resetPig').disabled=true;$('decisionPanel').inert=true;
  $('saveState').textContent='正在重置本耳标全部拍摄…';
  try{
    const result=await api('/api/reset-pig',{pig_id:pig});
    data.captures.forEach(c=>{if(result.decisions[c.id])c.decision=result.decisions[c.id];});
    if(!groupCaptures().some(c=>c.id===currentId)){
      const ids=groups();if(!ids.includes(groupId)){groupId=ids[0];referenceId=null;}currentId=groupCaptures()[0]?.id;
    }
    loadDraft();refresh();$('saveState').textContent='✓ 进度已保存';$('error').hidden=true;
    toast('耳标 '+pig+' 的 '+result.count+' 条拍摄已全部重置未审');
  }finally{saving=false;$('resetPig').disabled=false;$('decisionPanel').inert=false;}
}
function openZoom(src,title){ angle=0;$('zoomImg').style.transform='';$('zoomImg').classList.remove('quarter-turn');$('zoomImg').src=src;$('zoomTitle').textContent=title;$('zoom').showModal(); }
function exportScope(){return document.querySelector('input[name="exportScope"]:checked')?.value||'all';}
function exportCaptures(){
  const scope=exportScope();
  return data.captures.filter(c=>scope==='all'||(scope==='current'?c.id===currentId:selectedPigs.has(c.pig_id)));
}
function exportStatuses(){return [...document.querySelectorAll('[data-export-status]:checked')].map(input=>input.value);}
function defaultExportName(){
  const d=new Date(),pad=n=>String(n).padStart(2,'0');
  return '筛选_'+d.getFullYear()+pad(d.getMonth()+1)+pad(d.getDate())+'_'+pad(d.getHours())+pad(d.getMinutes())+pad(d.getSeconds())+'_'+String(d.getMilliseconds()).padStart(3,'0');
}
function renderExport(){
  const captures=exportCaptures(),statuses=exportStatuses(),counts={pending:0,keep:0,reject:0,unsure:0};
  captures.forEach(c=>counts[c.decision.status]++);
  $('exportSummary').innerHTML=Object.entries(counts).map(([s,n])=>`<div class="stat ${s}"><strong>${n}</strong><span>${labels[s]}</span></div>`).join('');
  const matched=captures.filter(c=>statuses.includes(c.decision.status));
  $('exportScopeSummary').textContent=`范围 ${new Set(captures.map(c=>c.pig_id)).size} 头 / ${captures.length} 条；本次导出 ${matched.length} 条（${statuses.map(s=>labels[s]+' '+counts[s]).join('、')||'尚未勾选状态'}）。`;
  const output=$('exportPath').value.trim(),name=$('exportName').value.trim();
  $('exportTarget').textContent=output&&name?'目标位置：'+output.replace(/[\\/]+$/,'')+(output.includes('\\')?'\\':'/')+name:'';
}
async function exportOpen(){
  if(!await persistDraft())return;
  if(!data.source){await openDirectory('source');return;}
  $('exportPath').value=data.output;
  $('exportName').value=defaultExportName();
  $('exportError').textContent='';
  renderExport();$('exportDialog').showModal();
  await pollExport();
}
async function startExport(){
  if(!await persistDraft())return;
  $('exportError').textContent='';
  const captures=exportCaptures(),statuses=exportStatuses();
  if(!captures.length){$('exportError').textContent='导出范围为空，请先勾选耳标或调整导出范围';return;}
  if(!statuses.length){$('exportError').textContent='请至少勾选一种筛选状态';return;}
  if(!captures.some(c=>statuses.includes(c.decision.status))){$('exportError').textContent='该范围内没有符合所选状态的拍摄';return;}
  if(!$('exportName').value.trim()){$('exportError').textContent='请填写结果文件夹名';$('exportName').focus();return;}
  $('exportStart').disabled=true;
  try{
    const output=$('exportPath').value.trim();
    if(output!==data.output){
      const next=await api('/api/output',{path:output});installData(next,false);
    }
    const scope=exportScope(),options={scope,statuses,folder_name:$('exportName').value.trim()};
    if(scope==='current')options.capture_ids=[currentId];
    else if(scope==='checked')options.pig_ids=[...selectedPigs];
    await api('/api/export',options);
    await pollExport();
  }catch(e){$('exportStart').disabled=false;$('exportError').textContent=e.message||String(e);}
}
async function pollExport(){
  clearTimeout(exportTimer);
  const job=await api('/api/export'),running=job?.status==='running';
  $('exportStart').disabled=running;
  $('exportOptions').disabled=running;
  $('exportChooseOutput').disabled=running;
  if(!job)return;
  if(running){$('exportProgress').textContent=`正在复制并校验 ${job.done} / ${job.total} 个文件\n${job.current}\n请保持程序终端开启。`;exportTimer=setTimeout(()=>pollExport().catch(error),700);}
  else if(job.status==='complete'){$('exportProgress').textContent=`✓ 导出完成，文件已校验\n${job.path}`;$('exportStart').textContent='再次导出';}
  else if(job.status==='failed'){$('exportProgress').textContent=`导出未完成：${job.error}\n临时目录：${job.path||'尚未创建'}`;$('exportStart').textContent='重新导出';}
}

function bind(){
  try{setFiltersCollapsed(localStorage.getItem('pig-rgbd-filter-collapsed')==='true');}
  catch{setFiltersCollapsed(false);}
  $('toggleFilters').onclick=()=>{
    const collapsed=!$('filterPanel').hidden;
    setFiltersCollapsed(collapsed);
    try{localStorage.setItem('pig-rgbd-filter-collapsed',String(collapsed));}catch{}
  };
  for (const [id, mode] of [['chooseSource','source'],['exportChooseOutput','output']]){
    $(id).addEventListener('click', event=>{event.preventDefault();event.stopPropagation();openDirectory(mode).catch(error);});
  }
  $('selectAllPigs').onchange=()=>setVisiblePigsSelected($('selectAllPigs').checked);
  $('groups').addEventListener('change',e=>{const input=e.target.closest('[data-select-pig]');if(input)setPigSelected(input.dataset.selectPig,input.checked);});
  $('exportOptions').addEventListener('change',renderExport);
  $('exportName').oninput=renderExport;
  $('exportPath').oninput=renderExport;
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
  $('resetPig').onclick=()=>resetPig().catch(error);
  $('reasons').onclick=e=>{
    const details=e.target.closest('[data-reason-details]');
    if(details){openReasonDetails(reasonOptions()[Number(details.dataset.reasonDetails)]);return;}
    const b=e.target.closest('[data-reason]');if(b)toggleReason(reasonOptions()[Number(b.dataset.reason)]);
  };
  $('reasonDetailsClose').onclick=()=>$('reasonDetailsDialog').close();
  $('reasonDetailsDialog').addEventListener('cancel',e=>{if(reasonDeleting)e.preventDefault();});
  $('reasonDetailSelect').onclick=()=>{toggleReason(reasonDetail);$('reasonDetailsDialog').close();};
  $('reasonDelete').onclick=()=>deleteCustomReason();
  $('note').oninput=()=>{draftNote=$('note').value;markDirty();};
  $('addReason').onclick=()=>openReasonDialog();
  $('noteToReason').onclick=()=>openReasonDialog(true);
  $('reasonClose').onclick=()=>$('reasonDialog').close();
  $('reasonDialog').addEventListener('cancel',e=>{if(reasonSaving)e.preventDefault();});
  $('reasonForm').onsubmit=e=>{e.preventDefault();saveCustomReason();};
  $('saveNote').onclick=()=>persistDraft().then(result=>{if(result)toast('原因与备注已保存');}).catch(error);
  $('exportOpen').onclick=()=>exportOpen().catch(error);
  $('exportClose').onclick=()=>$('exportDialog').close();
  $('exportStart').onclick=()=>startExport().catch(e=>{$('exportError').textContent=e.message||String(e);});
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
  $('exportPath').value=data.output;
  $('exportChooseOutput').disabled=!data.source;
  if(reset){
    loadSelection();
    $('search').value='';$('status').value='';
    $('sensor').replaceChildren(new Option('全部相机',''));
    data.sensors.forEach(s=>$('sensor').append(new Option(`${s.sensor} · ${s.pigs}头 / ${s.captures}次`,s.sensor)));
    groupId=groups()[0];currentId=groupCaptures()[0]?.id;referenceId=null;
    loadDraft();$('exportProgress').textContent='';$('exportStart').textContent='开始导出';
  }
  refresh();$('saveState').textContent=data.source?'✓ 进度已保存':'请选择数据目录';
}
async function openDirectory(mode){
  if(directoryLoading)return;
  if(!await persistDraft())return;
  if(mode==='output'&&!data.source){toast('请先选择数据目录');return;}
  directoryLoading=true;
  $('chooseSource').disabled=true;$('exportChooseOutput').disabled=true;
  $('saveState').textContent='请在系统弹窗中选择文件夹…';
  try{
    const result=await api('/api/pick-directory',{mode,path:mode==='source'?data.source:($('exportPath').value||data.output)});
    if(!result.path)return;
    $('saveState').textContent=mode==='source'?'正在扫描数据目录…':'正在更新导出目录…';
    const next=await api(mode==='source'?'/api/source':'/api/output',{path:result.path});
    if(mode==='source')clearTimeout(exportTimer);
    installData(next,mode==='source');
    if(mode==='output'&&$('exportDialog').open)renderExport();
    $('error').hidden=true;
    toast(mode==='source'?`已载入 ${next.captures.length} 次拍摄`:'导出目录已更新');
  }finally{
    directoryLoading=false;$('chooseSource').disabled=false;$('exportChooseOutput').disabled=!data.source;
    $('saveState').textContent=data.source?'✓ 进度已保存':'请选择数据目录';
  }
}

async function init(){
  try{
    const next=await api('/api/data');bind();installData(next);
    if(data.startup_warning)toast(data.startup_warning);
    if(!data.source)await openDirectory('source');
  }catch(e){error(e);$('pigTitle').textContent='加载失败';}
}
init();
