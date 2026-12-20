// SPDX-License-Identifier: AGPL-3.0-only
// SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
/* 任务列表：筛选、轮询、详情展开、取消、删除与产物下载。 */

import { $, esc } from 'app/kernel/dom.js';
import { isAbortError } from 'app/kernel/view.js';
import { downloadTaskFile } from 'app/kernel/download.js';

const LIST_POLL_MS=1000;
const DETAIL_POLL_MS=400;
const STATE_LABEL={pending:'等待中',running:'进行中',done:'已完成',
                   error:'失败',cancelled:'已取消'};
const KIND_LABEL={export:'导出',source:'数据源更新',
                  placeholder:'占位符加载',script:'脚本',
                  'image-cache':'图片缓存'};
const KIND_ORDER=['export','source','placeholder','script','image-cache'];

function idOf(t){ return String(t.kind||'')+'\0'+String(t.key||''); }
function stateLabel(s){ return STATE_LABEL[s]||s||'未知'; }
function kindLabel(k){ return KIND_LABEL[k]||k||'未知类型'; }
function taskTitle(t){
  return t.title||`${t.kind||''}:${t.key||''}`;
}
function fmtElapsed(seconds){
  const s=Math.max(0,Math.floor(Number(seconds)||0));
  if(s<60) return `${s}s`;
  if(s<3600) return `${Math.floor(s/60)}m${String(s%60).padStart(2,'0')}s`;
  return `${Math.floor(s/3600)}h${String(Math.floor((s%3600)/60)).padStart(2,'0')}m`;
}

export function createTasksDomain({ transport }){
  let signal=null;
  let active=false;
  let tasks=[];
  let rows=new Map();          // id -> {el}
  let expanded=new Set();      // id
  let details=new Map();       // id -> snapshot
  let filters={q:'',kind:'',state:''};
  let listTimer=0;
  let detailTimer=0;
  let listInFlight=false;
  let detailInFlight=false;

  function setMsg(text, kind){
    const el=$('task-list-msg');
    if(!el) return;
    el.textContent=text||'';
    el.className='tp-msg'+(kind?' '+kind:'');
  }

  function findTask(id){ return tasks.find(t=>idOf(t)===id); }

  function filteredTasks(){
    const q=filters.q.trim().toLowerCase();
    return tasks.filter(t=>{
      if(filters.kind&&t.kind!==filters.kind) return false;
      if(filters.state&&t.state!==filters.state) return false;
      if(!q) return true;
      const hay=[t.title,t.kind,t.key,t.id,kindLabel(t.kind),taskTitle(t)]
        .filter(Boolean).join('\n').toLowerCase();
      return hay.includes(q);
    });
  }

  function detailHtml(t){
    const files=Object.keys(t.files||{});
    const logs=Array.isArray(t.logs)?t.logs:[];
    const filesHtml=files.length
      ? `<div class="task-files"><div class="task-section-title">产物（${files.length}）</div><div class="task-file-list">`
        +files.map(name=>`<button type="button" class="tp-file-btn" data-action="download" data-kind="${esc(t.kind)}" data-key="${esc(t.key)}" data-file="${esc(name)}">下载 ${esc(name)}</button>`).join('')
        +'</div></div>'
      : '';
    return `<div class="task-detail">
      <div class="task-detail-grid">
        <div><span>任务 ID</span><b>${esc(t.id||'—')}</b></div>
        <div><span>标识</span><b>${esc(t.kind)}:${esc(t.key)}</b></div>
        <div><span>状态</span><b>${esc(stateLabel(t.state))}</b></div>
        <div><span>阶段</span><b>${esc(t.phase||'—')}</b></div>
        <div><span>进度</span><b>${esc(t.done||0)} / ${esc(t.total||0)}</b></div>
        <div><span>耗时</span><b>${esc(fmtElapsed(t.elapsed))}</b></div>
      </div>
      ${t.message?`<div class="task-message">${esc(t.message)}</div>`:''}
      ${t.current?`<div class="task-current">当前：${esc(t.current)}</div>`:''}
      ${t.error?`<div class="task-error">${esc(t.error)}</div>`:''}
      ${filesHtml}
      <div class="task-section-title">日志${logs.length?`（最近 ${logs.length} 行）`:''}</div>
      <pre class="task-logs">${logs.length?esc(logs.join('\n')):'（暂无日志）'}</pre>
    </div>`;
  }

  function rowHtml(t, isExpanded){
    const state=t.state||'';
    const running=state==='pending'||state==='running';
    const done=Number(t.done)||0;
    const total=Number(t.total)||0;
    const pct=total>0?Math.min(100,Math.max(0,done*100/total)):0;
    const filesCount=Object.keys(t.files||{}).length;
    const progress=total>0||running
      ? `<div class="task-progress-row">
          <div class="task-bar"><i style="width:${pct.toFixed(1)}%"></i></div>
          <span class="task-progress-text">${esc(done)}/${esc(total)}${t.current?' · '+esc(t.current):''}</span>
        </div>`
      : '';
    return `<div class="task-row-main">
        <button type="button" class="task-toggle" data-action="toggle" data-kind="${esc(t.kind)}" data-key="${esc(t.key)}" aria-expanded="${isExpanded?'true':'false'}">
          <span class="task-state st-${esc(state)}"><i></i>${esc(stateLabel(state))}</span>
          <span class="task-title" title="${esc(taskTitle(t))}">${esc(taskTitle(t))}</span>
          <span class="task-kind">${esc(kindLabel(t.kind))}</span>
          <span class="task-id" title="${esc(t.key)}">${esc(t.key)}</span>
          <span class="task-elapsed">${esc(fmtElapsed(t.elapsed))}</span>
          <span class="task-files-count">${filesCount} 产物</span>
          <span class="task-caret">${isExpanded?'▾':'▸'}</span>
        </button>
        <div class="task-row-actions">
          ${running?'<button type="button" class="tp-btn sm" data-action="cancel" data-kind="'+esc(t.kind)+'" data-key="'+esc(t.key)+'">取消</button>':''}
          <button type="button" class="tp-btn sm danger" data-action="delete" data-kind="${esc(t.kind)}" data-key="${esc(t.key)}">删除</button>
        </div>
      </div>
      ${progress}
      ${isExpanded?detailHtml(t):''}`;
  }

  function updateRow(t){
    const id=idOf(t);
    const isExpanded=expanded.has(id);
    const detail=details.get(id);
    const view=isExpanded&&detail?{...t,...detail}:t;
    let row=rows.get(id);
    if(!row){
      row={el:document.createElement('article')};
      rows.set(id,row);
    }
    const oldLogs=row.el.querySelector('.task-logs');
    const oldTop=oldLogs?oldLogs.scrollTop:0;
    const stick=oldLogs?!oldLogs.scrollHeight||
      (oldLogs.scrollHeight-oldLogs.scrollTop-oldLogs.clientHeight<24):true;
    row.el.className='task-row'+(isExpanded?' open':'')+((view.state==='pending'||view.state==='running')?' running':'');
    row.el.dataset.kind=view.kind||'';
    row.el.dataset.key=view.key||'';
    row.el.innerHTML=rowHtml(view, isExpanded);
    if(isExpanded){
      const nextLogs=row.el.querySelector('.task-logs');
      if(nextLogs) nextLogs.scrollTop=stick?nextLogs.scrollHeight:oldTop;
    }
  }

  function renderSummary(){
    const running=tasks.filter(t=>t.state==='pending'||t.state==='running').length;
    const failed=tasks.filter(t=>t.state==='error').length;
    const el=$('tasks-summary');
    if(el){
      let text=`进行中 ${running} · 全部 ${tasks.length}`;
      if(failed) text+=` · 失败 ${failed}`;
      el.textContent=text;
    }
  }

  function renderKindFilter(){
    const sel=$('task-kind-filter');
    if(!sel) return;
    const kinds=[];
    for(const k of KIND_ORDER) if(tasks.some(t=>t.kind===k)) kinds.push(k);
    for(const t of tasks) if(t.kind&&!kinds.includes(t.kind)) kinds.push(t.kind);
    if(filters.kind&&!kinds.includes(filters.kind)) kinds.push(filters.kind);
    const options=['<option value="">全部类型</option>']
      .concat(kinds.map(k=>`<option value="${esc(k)}">${esc(kindLabel(k))}</option>`));
    sel.innerHTML=options.join('');
    sel.value=filters.kind;
  }

  function renderAll(){
    renderSummary();
    renderKindFilter();
    const list=$('task-list');
    const empty=$('task-list-empty');
    if(!list) return;
    const currentIds=new Set(tasks.map(idOf));
    for(const [id,row] of [...rows]){
      if(!currentIds.has(id)){
        row.el.remove();
        rows.delete(id);
        expanded.delete(id);
        details.delete(id);
      }
    }
    for(const t of tasks) updateRow(t);
    const filtered=filteredTasks();
    const visible=new Set(filtered.map(idOf));
    for(const t of filtered){
      const row=rows.get(idOf(t));
      if(row){
        row.el.hidden=false;
        list.appendChild(row.el);
      }
    }
    for(const [id,row] of rows){
      if(!visible.has(id)) row.el.hidden=true;
    }
    if(empty){
      empty.hidden=filtered.length>0;
      empty.textContent=tasks.length?'没有匹配筛选条件的任务':'暂无任务';
    }
    if(!$('task-list-msg').textContent&&tasks.length===0)
      setMsg('还没有任务，可在左侧选择类型新建。');
  }

  function scheduleList(){
    clearTimeout(listTimer);
    listTimer=0;
    if(!active||document.hidden) return;
    if(!tasks.some(t=>t.state==='pending'||t.state==='running')) return;
    listTimer=setTimeout(()=>{ listTimer=0; loadTasks(); }, LIST_POLL_MS);
  }

  function scheduleDetail(){
    clearTimeout(detailTimer);
    detailTimer=0;
    if(!active||document.hidden||!expanded.size) return;
    const activeDetail=[...expanded].some(id=>{
      const t=details.get(id)||findTask(id);
      return t&&(t.state==='pending'||t.state==='running');
    });
    if(!activeDetail) return;
    detailTimer=setTimeout(()=>{ detailTimer=0; loadExpandedDetails(); }, DETAIL_POLL_MS);
  }

  async function loadDetail(kind,key){
    if(!active||!signal) return;
    try{
      const snap=await transport.getJson(
        '/api/task?kind='+encodeURIComponent(kind)+'&key='+encodeURIComponent(key),
        {signal});
      if(!active) return;
      const id=idOf({kind,key});
      details.set(id,snap);
      const base=findTask(id);
      if(base) updateRow({...base,...snap});
    }catch(err){
      if(isAbortError(err)) return;
    }
    scheduleDetail();
  }

  async function loadExpandedDetails(){
    if(!active||detailInFlight||!signal) return;
    detailInFlight=true;
    let fetched=false;
    try{
      for(const id of [...expanded]){
        if(!active||!signal||signal.aborted) break;
        const detail=details.get(id);
        const base=findTask(id);
        const cur=detail||base;
        if(!cur) continue;
        if(detail&&detail.state!=='pending'&&detail.state!=='running') continue;
        if(!base&&detail&&detail.state!=='pending'&&detail.state!=='running') continue;
        const kind=cur.kind, key=cur.key;
        if(!kind||key===undefined) continue;
        try{
          const snap=await transport.getJson(
            '/api/task?kind='+encodeURIComponent(kind)+'&key='+encodeURIComponent(key),
            {signal});
          if(!active) return;
          details.set(id,snap);
          const t=findTask(id)||snap;
          if(rows.has(id)) updateRow({...t,...snap});
          fetched=true;
        }catch(err){
          if(isAbortError(err)) return;
        }
      }
    }finally{
      detailInFlight=false;
      if(fetched) scheduleDetail();
    }
  }

  async function loadTasks(){
    if(!active||listInFlight||!signal) return;
    listInFlight=true;
    try{
      const data=await transport.getJson('/api/tasks', {signal});
      if(!active) return;
      tasks=Array.isArray(data)?data:[];
      setMsg('');
      renderAll();
      scheduleList();
      scheduleDetail();
      if(expanded.size) loadExpandedDetails();
    }catch(err){
      if(isAbortError(err)) return;
      if(!active) return;
      setMsg('任务列表加载失败：'+(err&&err.message?err.message:err),'error');
      scheduleList();
      if(!listTimer&&!document.hidden){
        listTimer=setTimeout(()=>{ listTimer=0; loadTasks(); }, 2000);
      }
    }finally{
      listInFlight=false;
    }
  }

  async function refreshNow(){
    if(!active) return;
    clearTimeout(listTimer);
    clearTimeout(detailTimer);
    listTimer=0;
    detailTimer=0;
    if(listInFlight){
      setTimeout(()=>{ if(active) loadTasks(); }, 120);
    }else{
      await loadTasks();
    }
    if(expanded.size&&!detailInFlight) await loadExpandedDetails();
  }

  function toggleExpand(kind,key){
    const id=idOf({kind,key});
    if(expanded.has(id)){
      expanded.delete(id);
      const t=findTask(id);
      if(t) updateRow(t);
      scheduleDetail();
      return;
    }
    expanded.add(id);
    const t=findTask(id);
    if(t){
      updateRow(t);
      loadDetail(kind,key);
    }
  }

  async function cancelTask(kind,key,btn){
    if(btn) btn.disabled=true;
    try{
      await transport.postJson('/api/tasks/cancel',{kind,key},{signal});
      setMsg('');
      await refreshNow();
    }catch(err){
      if(!isAbortError(err))
        setMsg('取消失败：'+(err&&err.message?err.message:err),'error');
      if(btn&&btn.isConnected) btn.disabled=false;
    }
  }

  async function deleteTask(kind,key,btn){
    const label=`${kindLabel(kind)} ${key}`;
    if(!window.confirm(`删除任务「${label}」？\n运行中的任务会先请求取消，收尾后自动清理临时目录与产物。`))
      return;
    if(btn) btn.disabled=true;
    try{
      await transport.postJson('/api/tasks/delete',{kind,key},{signal});
      const id=idOf({kind,key});
      expanded.delete(id);
      details.delete(id);
      const row=rows.get(id);
      if(row){ row.el.remove(); rows.delete(id); }
      setMsg('');
      await refreshNow();
    }catch(err){
      if(!isAbortError(err))
        setMsg('删除失败：'+(err&&err.message?err.message:err),'error');
      if(btn&&btn.isConnected) btn.disabled=false;
    }
  }

  function onListClick(e){
    const el=e.target.closest('[data-action]');
    if(!el) return;
    const action=el.dataset.action;
    const kind=el.dataset.kind||'';
    const key=el.dataset.key||'';
    if(action==='toggle'){
      e.preventDefault();
      toggleExpand(kind,key);
      return;
    }
    if(action==='download'){
      e.preventDefault();
      downloadTaskFile(transport,kind,key,el.dataset.file||'');
      return;
    }
    if(action==='cancel'){
      e.preventDefault();
      cancelTask(kind,key,el);
      return;
    }
    if(action==='delete'){
      e.preventDefault();
      deleteTask(kind,key,el);
    }
  }

  function onVisibility(){
    if(!active) return;
    if(document.hidden){
      clearTimeout(listTimer);
      clearTimeout(detailTimer);
      listTimer=0;
      detailTimer=0;
    }else{
      refreshNow();
    }
  }

  function start(nextSignal){
    signal=nextSignal;
    active=true;
    tasks=[];
    rows=new Map();
    expanded=new Set();
    details=new Map();
    filters={q:'',kind:'',state:''};
    listInFlight=false;
    detailInFlight=false;
    clearTimeout(listTimer);
    clearTimeout(detailTimer);
    listTimer=0;
    detailTimer=0;

    const q=$('task-search'), kf=$('task-kind-filter'), sf=$('task-state-filter');
    if(q) q.value='';
    if(kf) kf.value='';
    if(sf) sf.value='';
    const list=$('task-list');
    if(list) list.innerHTML='';
    const empty=$('task-list-empty');
    if(empty) empty.hidden=true;
    setMsg('');

    if(q) q.addEventListener('input', ()=>{ filters.q=q.value; renderAll(); }, {signal});
    if(kf) kf.addEventListener('change', ()=>{ filters.kind=kf.value; renderAll(); }, {signal});
    if(sf) sf.addEventListener('change', ()=>{ filters.state=sf.value; renderAll(); }, {signal});
    const refresh=$('btn-task-refresh');
    if(refresh) refresh.addEventListener('click', ()=>{ refreshNow(); }, {signal});
    if(list) list.addEventListener('click', onListClick, {signal});
    document.addEventListener('visibilitychange', onVisibility, {signal});
    loadTasks();
  }

  function stop(){
    active=false;
    clearTimeout(listTimer);
    clearTimeout(detailTimer);
    listTimer=0;
    detailTimer=0;
    listInFlight=false;
    detailInFlight=false;
    rows=new Map();
    expanded=new Set();
    details=new Map();
    tasks=[];
    const list=$('task-list');
    if(list) list.innerHTML='';
    signal=null;
  }

  return { start, stop, refreshNow };
}
