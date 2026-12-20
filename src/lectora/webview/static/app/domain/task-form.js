// SPDX-License-Identifier: AGPL-3.0-only
// SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
/* 新建任务：类型选择 + 后端 schema 驱动的通用表单。 */

import { $, esc } from 'app/kernel/dom.js';
import { isAbortError } from 'app/kernel/view.js';

function cloneValue(v){
  if(Array.isArray(v)) return v.map(x=>(x&&typeof x==='object')?{...x}:x);
  return v;
}

function defaultFor(field){
  switch(field.kind){
    case 'boolean': return false;
    case 'multiselect':
    case 'text_list':
    case 'content_targets': return [];
    case 'number': return field.default!==undefined?field.default:'';
    default: return field.default!==undefined?field.default:'';
  }
}

function valueFor(field, values){
  if(Object.prototype.hasOwnProperty.call(values,field.key))
    return values[field.key];
  if(field.default!==undefined) return cloneValue(field.default);
  return defaultFor(field);
}

function errorText(err){
  const raw=err&&err.message?err.message:String(err);
  if(/HTTP 401/.test(raw))
    return '未授权：请点击右上角「授权」，勾选所需权限组后重试';
  return raw;
}

export function createTaskForm({ transport, openTargetPicker, onCreated }){
  let signal=null;
  let types=[];
  let typeId='';
  let schema=null;
  let values={};
  let schemaSeq=0;
  let submitting=false;

  function setMsg(text, kind){
    const el=$('task-form-msg');
    if(!el) return;
    el.textContent=text||'';
    el.className='tp-msg'+(kind?' '+kind:'');
  }

  function formEl(){ return $('task-form'); }

  function setControlsDisabled(disabled){
    const btn=formEl()&&formEl().querySelector('#task-submit');
    if(btn) btn.disabled=disabled||submitting;
    const sel=$('task-type-select');
    if(sel&&types.length) sel.disabled=disabled||submitting;
  }

  function readFormValues(){
    if(!schema) return {};
    const out={};
    const root=formEl();
    for(const field of schema.fields||[]){
      const key=field.key;
      const controls=root
        ? [...root.querySelectorAll('[data-field]')].filter(el=>el.dataset.field===key)
        : [];
      switch(field.kind){
        case 'boolean':{
          const cb=controls[0];
          out[key]=cb?cb.checked:!!values[key];
          break;
        }
        case 'multiselect':{
          out[key]=controls.filter(el=>el.checked).map(el=>el.value);
          break;
        }
        case 'text_list':{
          const ta=controls[0];
          const raw=ta?ta.value:'';
          out[key]=raw.split('\n').map(s=>s.trim()).filter(Boolean);
          break;
        }
        case 'content_targets':{
          out[key]=Array.isArray(values[key])?cloneValue(values[key]):[];
          break;
        }
        case 'number':{
          const input=controls[0];
          if(!input||input.value.trim()===''){ out[key]=undefined; break; }
          const n=Number(input.value);
          out[key]=Number.isFinite(n)?n:NaN;
          break;
        }
        default:{
          const input=controls[0];
          out[key]=input?input.value.trim():'';
        }
      }
    }
    return out;
  }

  function mergeValues(nextSchema, prev){
    const out={};
    for(const field of nextSchema.fields||[]){
      const key=field.key;
      if(Object.prototype.hasOwnProperty.call(prev,key)){
        out[key]=cloneValue(prev[key]);
      }else if(field.default!==undefined){
        out[key]=cloneValue(field.default);
      }else{
        out[key]=defaultFor(field);
      }
    }
    return out;
  }

  function fieldFullWidth(field){
    return ['content_targets','multiselect','text_list','suggest'].includes(field.kind)
      || ['targets','format','name','tags','override'].includes(field.key);
  }

  function renderControl(field, value){
    const key=field.key;
    const id='tf-'+key;
    const kind=field.kind;
    const placeholder=field.placeholder?` placeholder="${esc(field.placeholder)}"`:'';
    if(kind==='boolean'){
      return `<input id="${esc(id)}" type="checkbox" data-field="${esc(key)}"${value?' checked':''}>`;
    }
    if(kind==='multiselect'){
      const options=Array.isArray(field.options)?field.options:[];
      const picked=Array.isArray(value)?value.map(String):[];
      if(!options.length) return '<div class="tp-hint">暂无可选项</div>';
      const optionHtml=opt=>
        `<label class="tp-option"><input type="checkbox" data-field="${esc(key)}" value="${esc(opt.value)}"${picked.includes(String(opt.value))?' checked':''}><span>${esc(opt.label||opt.value)}</span></label>`;
      const groups=[];
      const byGroup=new Map();
      for(const opt of options){
        const name=String(opt.group||'');
        if(!byGroup.has(name)){ byGroup.set(name,[]); groups.push(name); }
        byGroup.get(name).push(opt);
      }
      if(groups.length===1&&!groups[0]){
        return `<div class="tp-multiselect">`+options.map(optionHtml).join('')+`</div>`;
      }
      return `<div class="tp-multiselect">`+groups.map(name=>
        `<div class="tp-opt-group">${name?`<div class="tp-opt-title">${esc(name)}</div>`:''}${byGroup.get(name).map(optionHtml).join('')}</div>`
      ).join('')+`</div>`;
    }
    if(kind==='text_list'){
      const lines=Array.isArray(value)?value.join('\n'):String(value||'');
      return `<textarea id="${esc(id)}" data-field="${esc(key)}" rows="2"${placeholder}>${esc(lines)}</textarea>`;
    }
    if(kind==='content_targets'){
      const targets=Array.isArray(value)?value:[];
      const chips=targets.length
        ? targets.map((t,i)=>`<span class="pk-chip"><span class="pk-chip-text" title="${esc(t.path||'根目录')}">${esc(t.path||'根目录')}</span><button type="button" class="pk-chip-x" data-remove-target="${i}" data-target-key="${esc(key)}" aria-label="移除">×</button></span>`).join('')
        : '<span class="tp-hint">尚未选择目标</span>';
      return `<div class="tp-targets" data-targets-key="${esc(key)}">
        <div class="tp-target-chips">${chips}</div>
        <button type="button" class="tp-btn" data-pick-targets="${esc(key)}">选择目标</button>
      </div>`;
    }
    if(kind==='select'){
      const options=Array.isArray(field.options)?field.options:[];
      const cur=value===undefined||value===null?'':String(value);
      return `<select id="${esc(id)}" data-field="${esc(key)}"${field.refresh?' data-refresh="1"':''}>`
        +`<option value="">请选择</option>`
        +options.map(opt=>`<option value="${esc(opt.value)}"${String(opt.value)===cur?' selected':''}>${esc(opt.label||opt.value)}</option>`).join('')
        +'</select>';
    }
    if(kind==='number'){
      const min=field.min!==undefined?` min="${esc(field.min)}"`:'';
      const max=field.max!==undefined?` max="${esc(field.max)}"`:'';
      const step=field.step!==undefined?` step="${esc(field.step)}"`:'';
      const cur=value===undefined||value===null?'':String(value);
      return `<input id="${esc(id)}" type="number" data-field="${esc(key)}" value="${esc(cur)}"${min}${max}${step}${placeholder}>`;
    }
    if(kind==='suggest'){
      const options=Array.isArray(field.options)?field.options:[];
      const listId='dl-'+key;
      const cur=value===undefined||value===null?'':String(value);
      return `<input id="${esc(id)}" type="text" data-field="${esc(key)}" value="${esc(cur)}"${placeholder} list="${esc(listId)}" autocomplete="off">`
        +`<datalist id="${esc(listId)}">`+options.map(opt=>`<option value="${esc(opt.value)}"></option>`).join('')+'</datalist>';
    }
    const cur=value===undefined||value===null?'':String(value);
    return `<input id="${esc(id)}" type="text" data-field="${esc(key)}" value="${esc(cur)}"${placeholder} autocomplete="off">`;
  }

  function renderForm(){
    const root=formEl();
    if(!root) return;
    if(!schema){
      root.innerHTML='<div class="tp-form-empty">请选择任务类型</div>';
      return;
    }
    const fields=schema.fields||[];
    let html='';
    if(schema.description)
      html+=`<div class="tp-type-desc">${esc(schema.description)}</div>`;
    if(!fields.length){
      html+='<div class="tp-form-empty">该类型没有可填写参数</div>';
    }else{
      for(const field of fields){
        const value=valueFor(field, values);
        const label=`<span class="tp-label-text">${esc(field.label||field.key)}</span>${field.required?'<b class="tp-req">*</b>':''}`;
        const desc=field.description?`<div class="tp-desc">${esc(field.description)}</div>`:'';
        const cls='tp-field'+(fieldFullWidth(field)?' full':'')+(field.kind==='boolean'?' tp-check-field':'');
        if(field.kind==='boolean'){
          html+=`<div class="${cls}" data-field-wrap="${esc(field.key)}">
            <label class="tp-check">${renderControl(field, value)}<span>${label}</span></label>
            ${desc}
          </div>`;
        }else{
          html+=`<div class="${cls}" data-field-wrap="${esc(field.key)}">
            <label class="tp-label" for="tf-${esc(field.key)}">${label}</label>
            ${renderControl(field, value)}
            ${desc}
          </div>`;
        }
      }
      html+=`<div class="tp-form-actions"><button id="task-submit" class="tp-btn primary" type="submit">创建任务</button></div>`;
    }
    root.innerHTML=html;
  }

  async function loadSchema(nextType, params, preserve){
    const seq=++schemaSeq;
    setMsg('');
    if(!nextType){
      schema=null;
      renderForm();
      return;
    }
    if(!preserve){
      formEl().innerHTML='<div class="tp-form-empty">正在加载表单…</div>';
      setControlsDisabled(true);
    }
    try{
      const data=await transport.postJson('/api/task-types/schema',
        {type:nextType, params:params||{}}, {signal});
      if(seq!==schemaSeq||!signal||signal.aborted) return;
      schema=data;
      values=mergeValues(data, values);
      renderForm();
      setControlsDisabled(false);
    }catch(err){
      if(isAbortError(err)||seq!==schemaSeq) return;
      schema=null;
      formEl().innerHTML=`<div class="tp-form-error">表单加载失败：${esc(errorText(err))}</div>`;
      setMsg('', '');
      setControlsDisabled(false);
    }
  }

  function onTypeChange(){
    const sel=$('task-type-select');
    typeId=sel?sel.value:'';
    schema=null;
    values={};
    schemaSeq++;
    setMsg('');
    if(!typeId){
      renderForm();
      return;
    }
    loadSchema(typeId, {}, false);
  }

  function refreshForField(){
    if(!schema||!typeId) return;
    const prev=readFormValues();
    values=prev;
    loadSchema(typeId, prev, true);
  }

  async function pickTargets(key){
    if(!schema) return;
    const prev=readFormValues();
    values=prev;
    const initial=Array.isArray(prev[key])?prev[key]:[];
    const picked=await openTargetPicker({ initial, signal });
    if(picked===null||!signal||signal.aborted) return;
    values={...readFormValues(), [key]:picked};
    renderForm();
  }

  function removeTarget(key, idx){
    const prev=readFormValues();
    const arr=(Array.isArray(prev[key])?prev[key]:[]).slice();
    if(!Number.isInteger(idx)||idx<0||idx>=arr.length) return;
    arr.splice(idx,1);
    values={...prev, [key]:arr};
    renderForm();
  }

  async function submitForm(){
    if(submitting||!schema||!typeId) return;
    const vals=readFormValues();
    values=vals;
    const params={};
    for(const field of schema.fields||[]){
      const key=field.key;
      const value=vals[key];
      const empty=value===undefined||value===null||value===''
        ||(Array.isArray(value)&&value.length===0);
      if(field.required&&empty){
        setMsg(`请填写：${field.label||key}`,'error');
        return;
      }
      if(field.kind==='boolean'){
        params[key]=!!value;
        continue;
      }
      if(Array.isArray(value)){
        params[key]=cloneValue(value);
        continue;
      }
      if(value===undefined||value===null||value==='') continue;
      if(field.kind==='number'){
        if(typeof value!=='number'||!Number.isFinite(value)){
          setMsg(`请输入有效数字：${field.label||key}`,'error');
          return;
        }
        params[key]=value;
        continue;
      }
      params[key]=value;
    }
    submitting=true;
    setControlsDisabled(true);
    setMsg('正在创建任务…');
    try{
      const out=await transport.postJson('/api/tasks',
        {type:typeId, params}, {signal});
      if(!signal||signal.aborted) return;
      const refs=Array.isArray(out&&out.tasks)?out.tasks:[];
      const msg=(out&&out.message)
        ||(refs.length?`已创建 ${refs.length} 个任务`:'已创建任务');
      setMsg(msg,'ok');
      if(onCreated) onCreated(out);
    }catch(err){
      if(isAbortError(err)) return;
      setMsg('创建失败：'+errorText(err),'error');
    }finally{
      submitting=false;
      if(signal&&!signal.aborted) setControlsDisabled(false);
    }
  }

  async function loadTypes(){
    const sel=$('task-type-select');
    if(!sel) return;
    schemaSeq++;
    schema=null;
    values={};
    types=[];
    typeId='';
    sel.disabled=true;
    sel.innerHTML='<option value="">加载中…</option>';
    formEl().innerHTML='<div class="tp-form-empty">正在加载任务类型…</div>';
    setMsg('');
    try{
      const list=await transport.getJson('/api/task-types', {signal});
      if(!signal||signal.aborted) return;
      types=Array.isArray(list)?list:[];
      if(!types.length){
        sel.innerHTML='<option value="">暂无可用任务类型</option>';
        formEl().innerHTML='<div class="tp-form-empty">暂无可用的任务类型</div>';
        return;
      }
      sel.innerHTML=types.map(t=>
        `<option value="${esc(t.id)}" title="${esc(t.description||'')}">${esc(t.label||t.id)}</option>`
      ).join('');
      sel.disabled=false;
      typeId=types[0].id;
      sel.value=typeId;
      await loadSchema(typeId, {}, false);
    }catch(err){
      if(isAbortError(err)) return;
      sel.innerHTML='<option value="">加载失败</option>';
      formEl().innerHTML=`<div class="tp-form-error">任务类型加载失败：${esc(errorText(err))}</div>`;
    }
  }

  function start(nextSignal){
    signal=nextSignal;
    submitting=false;
    const sel=$('task-type-select');
    sel.addEventListener('change', onTypeChange, {signal});
    const form=formEl();
    form.addEventListener('change', e=>{
      const el=e.target.closest('[data-refresh="1"]');
      if(el) refreshForField();
    }, {signal});
    form.addEventListener('submit', e=>{
      e.preventDefault();
      submitForm();
    }, {signal});
    form.addEventListener('click', e=>{
      const pick=e.target.closest('[data-pick-targets]');
      if(pick){
        e.preventDefault();
        pickTargets(pick.dataset.pickTargets||'');
        return;
      }
      const rm=e.target.closest('[data-remove-target]');
      if(rm){
        e.preventDefault();
        removeTarget(rm.dataset.targetKey||'', Number(rm.dataset.removeTarget));
      }
    }, {signal});
    loadTypes();
  }

  function stop(){
    schemaSeq++;
    submitting=false;
    types=[];
    schema=null;
    values={};
    typeId='';
    signal=null;
  }

  return { start, stop };
}
