"use strict";
/* 导出面板：格式选项、请求体组装与任务轮询。 */

/* ---------------- 导出面板 ---------------- */
async function loadFormats(){
  const r=await apiFetch('/api/formats');
  FORMATS=await r.json();
  const sel=$('exp-format');
  sel.innerHTML=FORMATS.map(f=>`<option value="${esc(f.name)}">${esc(f.name)}</option>`).join('');
  const di=FORMATS.findIndex(f=>(f.method||{}).type==='docx' && (f.method||{}).columns===1);
  sel.selectedIndex=di>=0?di:0;
  sel.addEventListener('change',applyFormat);
  applyFormat();
}
function fmtByName(name){return FORMATS.find(f=>f.name===name)||FORMATS[0];}

/* 每个 UI 行覆盖的选项键（row id → key 列表）：行只在字段存在时显示。
   字段表来自 /api/formats 的 fields（= 该格式 pipeline 各模块 user_params）。 */
const ROW_KEYS={
  'row-font':       ['font'],
  'row-typography': ['size_pt','line_height'],
  'row-page':       ['page_size'],
  'row-margin':     ['margin_top_cm','margin_bottom_cm',
                     'margin_left_cm','margin_right_cm'],
  'row-opt':        ['header','page_numbers'],
  'row-warm':       ['warm_images'],
  'row-enc':        ['encoding'],
};
let CUR={fields:new Map(),defaults:{}};   // 当前格式的字段表 / 默认值

function curField(k){ return CUR.fields.get(k)||{}; }
/* 默认值：格式自带的 params 优先，其次模块 schema 的 default */
function curDef(k){
  return CUR.defaults[k]!==undefined ? CUR.defaults[k] : curField(k).default;
}
function setNum(id,v){ $(id).value=(v===undefined||v===null)?'':v; }

/* enum = 闭合取值集（固定下拉）；没有枚举时保留 HTML 里的缺省项 */
function fillEnum(sel,values,cur){
  const list=(values||[]).filter(v=>v!==undefined&&v!==null&&v!=='');
  if(!list.length) return;
  const want=(cur===undefined||cur===null||cur==='')?String(list[0]):String(cur);
  if(!list.map(String).includes(want)) list.push(want);
  sel.innerHTML=list.map(v=>`<option value="${esc(v)}">${esc(v)}</option>`).join('');
  sel.value=want;
}

/* examples = 建议值（不是限制）：datalist 只给提示，可输入任意值 */
function fillSuggest(listEl,values,cur){
  const list=(values||[]).filter(Boolean).map(String);
  if(cur!==undefined&&cur!==null&&cur!==''&&!list.includes(String(cur)))
    list.unshift(String(cur));
  listEl.innerHTML=list.map(v=>`<option value="${esc(v)}"></option>`).join('');
}

function applyFormat(){
  const f=fmtByName($('exp-format').value);
  if(!f) return;
  const fields=new Map();
  for(const x of (f.fields||[])) if(x&&x.key) fields.set(x.key,x);
  CUR={fields,defaults:Object.assign({},f.defaults||{})};
  $('exp-desc').textContent=f.description||'';
  for(const row in ROW_KEYS)
    $(row).style.display=ROW_KEYS[row].some(k=>fields.has(k))?'':'none';

  /* 字体：enum / examples 作建议项，仍可自定义（字体名或 .ttf/.ttc 路径） */
  const sel=$('exp-font-select'), custom=$('exp-font-custom');
  const fopts=(curField('font').enum||curField('font').examples||[]).filter(Boolean);
  const dFont=curDef('font');
  if(dFont&&!fopts.includes(dFont)) fopts.unshift(dFont);
  sel.innerHTML=fopts.map(x=>`<option value="${esc(x)}">${esc(x)}</option>`).join('')
    + `<option value="__custom__">自定义字体路径…</option>`;
  const cur=custom.value.trim();
  if(fopts.includes(cur)){ sel.value=cur; custom.style.display='none'; }
  else if(cur){ sel.value='__custom__'; custom.style.display=''; }
  else{ sel.value=(dFont&&fopts.includes(dFont))?dFont:(fopts[0]||'');
        custom.style.display=fopts.length?'none':''; }
  sel.onchange=()=>{
    if(sel.value==='__custom__'){ custom.style.display=''; custom.focus(); }
    else custom.style.display='none';
  };

  fillEnum($('exp-page'),curField('page_size').enum,curDef('page_size'));
  fillSuggest($('exp-enc-list'),curField('encoding').examples,
              curField('encoding').default);
  $('exp-enc').value=curDef('encoding')||'';
  setNum('exp-size',curDef('size_pt'));
  setNum('exp-line',curDef('line_height'));
  setNum('exp-mt',curDef('margin_top_cm'));
  setNum('exp-mb',curDef('margin_bottom_cm'));
  setNum('exp-ml',curDef('margin_left_cm'));
  setNum('exp-mr',curDef('margin_right_cm'));
  $('exp-header').checked=curDef('header')!==false;
  $('exp-pageno').checked=curDef('page_numbers')!==false;
  $('exp-warm').checked=curDef('warm_images')!==false;
}

function openExportPanel(){
  if(selection.size===0 && curSel.path!==null){
    selection.set(curSel.path,{path:curSel.path,kind:curSel.kind});
    document.querySelectorAll('#tree .selbox').forEach(cb=>{
      if(cb.dataset.path===curSel.path) cb.checked=true;
    });
    updateSelCount();
  }
  updateSelCount();
  $('export-result').innerHTML='';
  $('export-result').className='';
  $('exp-progress').style.display='none';
  $('mask').classList.add('show');
}

function currentFont(){
  return $('exp-font-select').value==='__custom__'
    ? $('exp-font-custom').value.trim()
    : $('exp-font-select').value;
}

async function doExport(){
  if(selection.size===0){
    $('export-result').textContent='请先勾选要导出的内容';
    $('export-result').className='error';
    return;
  }
  const f=fmtByName($('exp-format').value);
  const payload={targets:[...selection.values()],format:f.name,
                 name:$('exp-name').value.trim()};
  /* 只发该格式 fields 里的键（服务端按同一份 user_params 分发）；
     不支持的键不进请求体，空值也不发（空 = 用模块默认）。 */
  const OPT={
    font:()=>currentFont(),
    size_pt:()=>parseFloat($('exp-size').value),
    line_height:()=>parseFloat($('exp-line').value),
    page_size:()=>$('exp-page').value,
    margin_top:()=>parseFloat($('exp-mt').value),
    margin_bottom:()=>parseFloat($('exp-mb').value),
    margin_left:()=>parseFloat($('exp-ml').value),
    margin_right:()=>parseFloat($('exp-mr').value),
    encoding:()=>$('exp-enc').value.trim(),
    header:()=>$('exp-header').checked,
    page_numbers:()=>$('exp-pageno').checked,
    warm_images:()=>$('exp-warm').checked,
  };
  for(const k in OPT){
    if(!CUR.fields.has(k)) continue;
    const v=OPT[k]();
    if(v===undefined||v===null||v===''||(typeof v==='number'&&isNaN(v))) continue;
    payload[k]=v;
  }
  const btn=$('btn-do'); btn.disabled=true;
  $('export-result').textContent='正在创建导出任务…';
  $('export-result').className='';
  $('exp-progress').style.display='';
  $('exp-progress-fill').style.width='0%';
  $('exp-progress-text').textContent='准备中…';
  try{
    const r=await fetch('/api/export',{method:'POST',
      headers:{'Content-Type':'application/json'},
      body:JSON.stringify(payload)});
    const data=await r.json();
    if(!r.ok) throw new Error(data.error||'导出失败');
    await pollExport(data.task_id);
  }catch(err){
    $('export-result').textContent='✘ '+err.message;
    $('export-result').className='error';
    $('exp-progress').style.display='none';
  }finally{
    btn.disabled=false;
  }
}

async function pollExport(taskId){
  return new Promise((resolve,reject)=>{
    const res=$('export-result');
    let running=false;
    const iv=setInterval(async()=>{
      try{
        const s=await (await apiFetch('/api/task?kind=export&key='
                                       +encodeURIComponent(taskId))).json();
        if(s.state==='running'){
          // 第一次收到 running 就把结果行换成「正在导出」—— 还停在发起时
          // 那句「创建中」的文案上，会让人以为任务卡在创建阶段。
          if(!running){ running=true; res.textContent='正在导出…'; res.className=''; }
          const pct=s.total?s.done*100/s.total:0;
          $('exp-progress-fill').style.width=pct.toFixed(1)+'%';
          $('exp-progress-text').textContent=`正在导出 ${s.done}/${s.total}：${s.current||''}`;
        }else{
          clearInterval(iv);
          $('exp-progress').style.display='none';
          if(s.state==='done'){
            const names=Object.keys(s.files||{});
            $('export-result').innerHTML='✔ 已生成：'+
              names.map(x=>` <a class="dl" data-task="${esc(taskId)}" data-file="${esc(x)}">⬇ ${esc(x)}</a>`).join(' ');
            $('export-result').className='ok';
            $('export-result').querySelectorAll('a.dl').forEach(a=>{
              a.addEventListener('click',e=>{
                e.preventDefault();
                downloadFile(a.dataset.task,a.dataset.file);
              });
            });
            resolve();
          }else if(s.state==='cancelled'){
            reject(new Error('导出已取消'));
          }else{
            reject(new Error(s.error||'导出失败'));
          }
        }
      }catch(err){
        clearInterval(iv);
        reject(err);
      }
    },400);
  });
}

async function downloadFile(taskId,name){
  try{
    const r=await apiFetch('/tasks/export/'+encodeURIComponent(taskId)
                           +'/'+encodeURIComponent(name));
    if(!r.ok) throw new Error('HTTP '+r.status);
    const blob=await r.blob();
    const url=URL.createObjectURL(blob);
    const a=document.createElement('a');
    a.href=url; a.download=name;
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(()=>URL.revokeObjectURL(url),4000);
  }catch(err){
    alert('下载失败：'+err.message);
  }
}
