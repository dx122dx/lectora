/* 格式 schema、字段控件描述表、面板显隐与请求体组装。 */

import { $, esc } from 'app/kernel/dom.js';

/* 每个后端字段键对应的控件（kind 决定读写方式，row 决定所在行）。
   行只在至少一个字段存在时显示；字段表来自 /api/formats 的 fields。
   字段键与请求体键不同名的用 param 标注（服务端按请求体键取值）。 */
export const FIELD_CONTROLS={
  font:           { row:'row-font',       kind:'font' },
  size_pt:        { row:'row-typography', kind:'number',  el:'exp-size' },
  line_height:    { row:'row-typography', kind:'number',  el:'exp-line' },
  page_size:      { row:'row-page',       kind:'enum',    el:'exp-page' },
  margin_top_cm:  { row:'row-margin',     kind:'number',  el:'exp-mt', param:'margin_top' },
  margin_bottom_cm:{ row:'row-margin',    kind:'number',  el:'exp-mb', param:'margin_bottom' },
  margin_left_cm: { row:'row-margin',     kind:'number',  el:'exp-ml', param:'margin_left' },
  margin_right_cm:{ row:'row-margin',     kind:'number',  el:'exp-mr', param:'margin_right' },
  encoding:       { row:'row-enc',        kind:'suggest', el:'exp-enc', list:'exp-enc-list' },
  header:         { row:'row-opt',        kind:'checkbox',el:'exp-header' },
  page_numbers:   { row:'row-opt',        kind:'checkbox',el:'exp-pageno' },
  warm_images:    { row:'row-warm',       kind:'checkbox',el:'exp-warm' },
};

const FIELD_ROWS=[...new Set(Object.values(FIELD_CONTROLS).map(c=>c.row))];

export function createFormats({ transport }){
  let list=[];
  let CUR={fields:new Map(),defaults:{}};   // 当前格式的字段表 / 默认值

  function curField(k){ return CUR.fields.get(k)||{}; }
  /* 默认值：格式自带的 params 优先，其次模块 schema 的 default */
  function curDef(k){
    return CUR.defaults[k]!==undefined ? CUR.defaults[k] : curField(k).default;
  }
  function setNum(id,v){ $(id).value=(v===undefined||v===null)?'':v; }

  /* enum = 闭合取值集（固定下拉）；没有枚举时保留 HTML 里的缺省项 */
  function fillEnum(sel,values,cur){
    const values2=(values||[]).filter(v=>v!==undefined&&v!==null&&v!=='');
    if(!values2.length) return;
    const want=(cur===undefined||cur===null||cur==='')?String(values2[0]):String(cur);
    if(!values2.map(String).includes(want)) values2.push(want);
    sel.innerHTML=values2.map(v=>`<option value="${esc(v)}">${esc(v)}</option>`).join('');
    sel.value=want;
  }

  /* examples = 建议值（不是限制）：datalist 只给提示，可输入任意值 */
  function fillSuggest(listEl,values,cur){
    const values2=(values||[]).filter(Boolean).map(String);
    if(cur!==undefined&&cur!==null&&cur!==''&&!values2.includes(String(cur)))
      values2.unshift(String(cur));
    listEl.innerHTML=values2.map(v=>`<option value="${esc(v)}"></option>`).join('');
  }

  function currentFont(){
    return $('exp-font-select').value==='__custom__'
      ? $('exp-font-custom').value.trim()
      : $('exp-font-select').value;
  }

  function fieldValue(key){
    const c=FIELD_CONTROLS[key];
    switch(c.kind){
      case 'font': return currentFont();
      case 'number': return parseFloat($(c.el).value);
      case 'enum': return $(c.el).value;
      case 'suggest': return $(c.el).value.trim();
      case 'checkbox': return $(c.el).checked;
      default: return undefined;
    }
  }

  function applyFormat(){
    const f=byName($('exp-format').value);
    if(!f) return;
    const fields=new Map();
    for(const x of (f.fields||[])) if(x) fields.set(x.key,x);
    CUR={fields,defaults:Object.assign({},f.defaults||{})};
    $('exp-desc').textContent=f.description||'';
    for(const row of FIELD_ROWS)
      $(row).style.display=Object.keys(FIELD_CONTROLS)
        .some(k=>FIELD_CONTROLS[k].row===row&&fields.has(k))?'':'none';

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

  async function load(){
    list=await transport.getJson('/api/formats');
    const sel=$('exp-format');
    sel.innerHTML=list.map(f=>`<option value="${esc(f.name)}">${esc(f.name)}</option>`).join('');
    const di=list.findIndex(f=>(f.method||{}).type==='docx' && (f.method||{}).columns===1);
    sel.selectedIndex=di>=0?di:0;
    sel.addEventListener('change',applyFormat);
    applyFormat();
  }

  function byName(name){ return list.find(f=>f.name===name)||list[0]; }

  /* 只发该格式 fields 里的键（服务端按同一份 user_params 分发）；
     不支持的键不进请求体，空值也不发（空 = 用模块默认）。 */
  function buildPayload(base){
    const payload=Object.assign({},base);
    for(const k of Object.keys(FIELD_CONTROLS)){
      if(!CUR.fields.has(k)) continue;
      const v=fieldValue(k);
      if(v===undefined||v===null||v===''||(typeof v==='number'&&isNaN(v))) continue;
      payload[FIELD_CONTROLS[k].param||k]=v;
    }
    return payload;
  }

  return { load, byName, buildPayload, applyFormat };
}
