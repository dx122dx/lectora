// SPDX-License-Identifier: AGPL-3.0-only
// SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
/* 内容目标选择器：流式收齐目录项，按需分批渲染 DOM，避免大目录一次阻塞。 */

import { $, esc } from 'app/kernel/dom.js';
import { isAbortError } from 'app/kernel/view.js';

const INITIAL_CHILDREN=100;
const MORE_CHILDREN=100;

export function createContentPicker({ transport }){
  let nodeByPath=new Map();        // path -> node
  let selected=[];                 // [{path, kind, label}]
  let resolveOpen=null;
  let controller=null;
  let opening=0;
  let moreObserver=null;

  function isSelected(path, kind){
    return selected.some(x=>x.path===path&&x.kind===kind);
  }

  function syncCheckbox(path, kind, checked){
    const list=$('picker-list');
    if(!list) return;
    for(const cb of list.querySelectorAll('input[data-picker-select]')){
      if((cb.dataset.path||'')===path&&(cb.dataset.kind||'md')===kind)
        cb.checked=checked;
    }
  }

  function renderSelected(){
    const box=$('picker-selected');
    if(!selected.length){
      box.innerHTML='<span class="tp-hint">未选择目标</span>';
      return;
    }
    box.innerHTML=selected.map((x,i)=>
      `<span class="pk-chip">
        <span class="pk-chip-text" title="${esc(x.path||'根目录')}">${esc(x.label||x.path||'根目录')}</span>
        <button type="button" class="pk-chip-x" data-picker-remove="${i}" aria-label="移除">×</button>
      </span>`).join('');
  }

  function makeNode(item, parent, depth){
    const path=String(item&&item.path!==undefined?item.path:'');
    const kind=item&&item.kind==='dir'?'dir':'md';
    const title=String(item&&item.title||'');
    const name=String(item&&item.name||'');
    return {
      path, kind, title, name,
      label:title||name||path||'根目录',
      parent, depth,
      expanded:false, loading:false, loaded:false, error:'',
      children:[], rendered:0, lastTotal:0,
      visibleMore:false, el:null, rowEl:null, box:null, moreEl:null,
      labelEl:null, twistEl:null,
    };
  }

  function buildRow(node){
    const row=document.createElement('div');
    row.className='pk-row';
    row.style.paddingLeft=(8+node.depth*18)+'px';
    const isDir=node.kind==='dir';
    if(isDir){
      const tw=document.createElement('button');
      tw.type='button';
      tw.className='pk-twist';
      tw.dataset.pickerToggle=node.path;
      tw.setAttribute('aria-label','展开或折叠');
      tw.textContent=node.expanded?'▾':'▸';
      node.twistEl=tw;
      row.appendChild(tw);
    }else{
      const leaf=document.createElement('span');
      leaf.className='pk-twist leaf';
      row.appendChild(leaf);
    }
    const label=document.createElement('label');
    label.className='pk-check';
    const cb=document.createElement('input');
    cb.type='checkbox';
    cb.dataset.pickerSelect='1';
    cb.dataset.path=node.path;
    cb.dataset.kind=node.kind;
    cb.checked=isSelected(node.path,node.kind);
    label.appendChild(cb);
    const badge=document.createElement('span');
    badge.className='pk-badge';
    badge.textContent=isDir?'目录':'章节';
    label.appendChild(badge);
    const text=document.createElement('span');
    text.className='pk-label';
    text.title=node.label;
    text.textContent=node.label;
    node.labelEl=text;
    label.appendChild(text);
    if(node.path){
      const p=document.createElement('span');
      p.className='pk-path';
      p.textContent=node.path;
      label.appendChild(p);
    }
    row.appendChild(label);
    node.rowEl=row;
    return row;
  }

  function buildNodeEl(node){
    if(node.el) return node.el;
    const wrap=document.createElement('div');
    wrap.className='pk-node';
    wrap.dataset.pkPath=node.path;
    wrap.appendChild(buildRow(node));
    if(node.kind==='dir'){
      const box=document.createElement('div');
      box.className='pk-children';
      box.hidden=!node.expanded;
      wrap.appendChild(box);
      node.box=box;
      const more=document.createElement('div');
      more.className='pk-more';
      more.dataset.morePath=node.path;
      box.appendChild(more);
      node.moreEl=more;
      updateMore(node);
      if(moreObserver) moreObserver.observe(more);
    }
    node.el=wrap;
    return wrap;
  }

  function updateMore(node){
    const more=node.moreEl;
    if(!more) return;
    const total=node.children.length;
    const rem=total-node.rendered;
    more.style.paddingLeft='';
    if(node.error){
      more.hidden=false;
      more.className='pk-error';
      more.style.paddingLeft=(30+node.depth*18)+'px';
      more.textContent='加载失败：'+node.error;
      return;
    }
    if(rem>0){
      more.hidden=false;
      more.className='pk-more';
      more.innerHTML=`<button type="button" class="pk-more-btn" data-picker-more="${esc(node.path)}">显示更多（已显示 ${node.rendered} / ${total}${node.loading?'，正在加载…':''}）</button>`;
      return;
    }
    if(!node.loaded){
      more.hidden=false;
      more.className='pk-loading';
      more.style.paddingLeft=(30+node.depth*18)+'px';
      more.textContent=total?'正在加载更多…':'正在加载…';
      return;
    }
    if(total===0){
      more.hidden=false;
      more.className='pk-empty-row';
      more.style.paddingLeft=(30+node.depth*18)+'px';
      more.textContent='空目录';
      return;
    }
    more.hidden=true;
    more.className='pk-more';
    more.textContent='';
  }

  function showMore(node, limit=MORE_CHILDREN){
    if(!node||!node.box||node.error) return;
    const total=node.children.length;
    const end=Math.min(total,node.rendered+limit);
    if(end>node.rendered){
      const frag=document.createDocumentFragment();
      for(let i=node.rendered;i<end;i++){
        const child=node.children[i];
        frag.appendChild(child.el||buildNodeEl(child));
      }
      node.rendered=end;
      if(node.moreEl&&node.moreEl.parentNode===node.box)
        node.box.insertBefore(frag,node.moreEl);
      else
        node.box.appendChild(frag);
    }
    updateMore(node);
  }

  function setupObserver(){
    if(moreObserver){
      moreObserver.disconnect();
      moreObserver=null;
    }
    if(typeof IntersectionObserver==='undefined') return;
    moreObserver=new IntersectionObserver(entries=>{
      for(const entry of entries){
        const path=entry.target.dataset.morePath||'';
        const node=nodeByPath.get(path);
        if(!node) continue;
        if(entry.isIntersecting){
          node.visibleMore=true;
          showMore(node,MORE_CHILDREN);
        }else{
          node.visibleMore=false;
        }
      }
    },{root:$('picker-list'),rootMargin:'120px 0px'});
  }

  function loadChildren(node){
    if(node.kind!=='dir'||node.loading||node.loaded) return;
    const ac=controller;
    if(!ac||ac.signal.aborted) return;
    node.loading=true;
    node.error='';
    node.children=[];
    node.rendered=0;
    node.lastTotal=0;
    const box=node.box;
    if(!box) return;
    if(node.moreEl){
      for(const child of [...box.children]){
        if(child!==node.moreEl) child.remove();
      }
    }
    updateMore(node);
    if(node.moreEl&&moreObserver) moreObserver.observe(node.moreEl);

    const url=node.path
      ? '/api/node?path='+encodeURIComponent(node.path)+'&offset=0'
      : '/api/tree?offset=0';
    transport.openRows(url, {
      onHead:h=>{
        if(!node.path&&h&&h.root){
          node.title=String(h.root.title||node.title);
          node.name=String(h.root.name||node.name);
          node.label=node.title||node.name||'根目录';
          if(node.labelEl){
            node.labelEl.textContent=node.label;
            node.labelEl.title=node.label;
          }
        }
      },
      onItem:it=>{
        const child=makeNode(it,node,node.depth+1);
        if(!child.path||nodeByPath.has(child.path)) return;
        nodeByPath.set(child.path,child);
        node.children.push(child);
        if(node.children.length<=INITIAL_CHILDREN){
          const el=buildNodeEl(child);
          if(node.moreEl&&node.moreEl.parentNode===box)
            box.insertBefore(el,node.moreEl);
          else
            box.appendChild(el);
          node.rendered++;
          node.lastTotal=node.children.length;
          updateMore(node);
        }else if(node.visibleMore
                 &&node.children.length-node.rendered>=MORE_CHILDREN){
          showMore(node,MORE_CHILDREN);
          node.lastTotal=node.children.length;
        }else if(node.children.length-node.lastTotal>=MORE_CHILDREN){
          node.lastTotal=node.children.length;
          updateMore(node);
        }
      },
    }, {signal:ac.signal}).then(()=>{
      if(ac.signal.aborted) return;
      node.loading=false;
      node.loaded=true;
      updateMore(node);
      if(node.visibleMore) showMore(node,MORE_CHILDREN);
    }).catch(err=>{
      if(isAbortError(err)||ac.signal.aborted) return;
      node.loading=false;
      node.error=String(err&&err.message?err.message:err);
      updateMore(node);
    });
  }

  function toggleNode(path){
    if(controller&&controller.signal.aborted) return;
    const node=nodeByPath.get(path);
    if(!node||node.kind!=='dir') return;
    node.expanded=!node.expanded;
    if(node.twistEl) node.twistEl.textContent=node.expanded?'▾':'▸';
    if(node.box) node.box.hidden=!node.expanded;
    if(!node.expanded){
      node.visibleMore=false;
      return;
    }
    if(!node.loaded&&!node.loading){
      loadChildren(node);
    }else if(node.loaded&&node.children.length>node.rendered){
      showMore(node,MORE_CHILDREN);
    }
  }

  function finish(value){
    if(!resolveOpen) return;
    const resolve=resolveOpen;
    resolveOpen=null;
    const ac=controller;
    controller=null;
    if(ac) ac.abort();
    opening++;
    $('content-picker').hidden=true;
    resolve(value);
  }

  function close(value=null){ finish(value); }

  function open({ initial=[], signal }={}){
    finish(null);
    selected=(Array.isArray(initial)?initial:[]).map(x=>({
      path:typeof x.path==='string'?x.path:'',
      kind:x.kind==='dir'?'dir':'md',
      label:x.label||x.path||'根目录',
    }));
    nodeByPath=new Map();
    controller=new AbortController();
    const ac=controller;
    if(signal){
      if(signal.aborted) return Promise.resolve(null);
      signal.addEventListener('abort', ()=>close(null), {once:true});
    }
    $('content-picker').hidden=false;
    renderSelected();
    const list=$('picker-list');
    list.innerHTML='';
    setupObserver();
    const root=makeNode({path:'',kind:'dir',title:'根目录',name:''}, null, 0);
    root.expanded=true;
    nodeByPath.set('',root);
    list.appendChild(buildNodeEl(root));
    const promise=new Promise(resolve=>{ resolveOpen=resolve; });
    loadChildren(root);
    return promise;
  }

  function onPickChange(e){
    const cb=e.target.closest('[data-picker-select]');
    if(!cb) return;
    const path=cb.dataset.path||'';
    const kind=cb.dataset.kind==='dir'?'dir':'md';
    if(cb.checked){
      if(!isSelected(path,kind)){
        const node=nodeByPath.get(path);
        selected.push({path, kind,
          label:node?node.label:(path||'根目录')});
      }
    }else{
      selected=selected.filter(x=>!(x.path===path&&x.kind===kind));
    }
    renderSelected();
  }

  function onClick(e){
    if(e.target.closest('#picker-close')||e.target.closest('#picker-cancel')){
      close(null);
      return;
    }
    if(e.target.closest('#picker-ok')){
      close(selected.map(x=>({path:x.path, kind:x.kind})));
      return;
    }
    if(e.target.closest('#picker-clear')){
      selected=[];
      for(const cb of document.querySelectorAll('#picker-list input[data-picker-select]'))
        cb.checked=false;
      renderSelected();
      return;
    }
    const more=e.target.closest('[data-picker-more]');
    if(more){
      e.preventDefault();
      showMore(nodeByPath.get(more.dataset.pickerMore||''),MORE_CHILDREN);
      return;
    }
    const rm=e.target.closest('[data-picker-remove]');
    if(rm){
      const idx=Number(rm.dataset.pickerRemove);
      if(Number.isInteger(idx)&&idx>=0&&idx<selected.length){
        const removed=selected.splice(idx,1)[0];
        if(removed) syncCheckbox(removed.path,removed.kind,false);
        renderSelected();
      }
      return;
    }
    const tw=e.target.closest('[data-picker-toggle]');
    if(tw){
      e.preventDefault();
      toggleNode(tw.dataset.pickerToggle||'');
    }
  }

  /* 静态绑定：选择层只在任务页打开，关闭后 DOM 保留 */
  const mask=$('content-picker');
  mask.addEventListener('click', e=>{ if(e.target===mask) close(null); });
  mask.addEventListener('click', onClick);
  $('picker-list').addEventListener('change', onPickChange);
  document.addEventListener('keydown', e=>{
    if(e.key==='Escape'&&!mask.hidden) close(null);
  });

  return { open, close };
}
