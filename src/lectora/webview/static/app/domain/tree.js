/* 目录树：渲染、展开、行交互与定位联动。 */

import { $, esc, nextFrame } from 'app/kernel/dom.js';
import { tagBadges } from 'app/domain/tags.js';

function nodeIcon(n){ return `<span class="twist ${n.kind==='md'?'leaf':''}">▶</span>`; }
function nodeBadge(n){
  if(n.name==='' && n.kind==='dir') return '';
  return `<span class="b2">${esc(n.name)}</span>`;
}
function nodeMeta(n){
  if(n.kind==='dir'){
    if(n.n===undefined||n.n===0)
      return `<span class="tmeta" data-count="pending" data-path="${esc(n.path)}">…</span>`;
    return `<span class="tmeta" data-count="${n.n}">${n.n}</span>`;
  }
  return '';
}

export function createTree({ dataStream, counts, selection }){
  const TREE_FEEDS=new Map();     // 节点 path → 子层 feed
  let curSel={path:null,kind:null};

  function renderRow(n){
    const selCls=(curSel.path===n.path)?'sel':'';
    const inner=`<input type="checkbox" class="selbox" data-path="${esc(n.path)}" data-kind="${n.kind}" ${selection.has(n.path)?'checked':''}>
  ${nodeIcon(n)}${nodeBadge(n)}<span class="tlabel" title="${esc(n.title||'')}">${esc(n.title||'')}</span>${tagBadges(n.meta)}${nodeMeta(n)}`;
    if(n.kind==='md'){
      return `<div class="tnode ${selCls}" data-path="${esc(n.path)}" data-kind="md">
      <div class="tnode-row">${inner}</div></div>`;
    }
    return `<div class="tnode ${selCls}" data-path="${esc(n.path)}" data-kind="dir">
    <div class="tnode-row">${inner}</div>
    <div class="children" data-loaded="0" data-total="0"></div></div>`;
  }

  function loadTree(){
    const tree=$('tree');
    tree.innerHTML='';
    const st=dataStream.ensureNodeStream('tree',off=>dataStream.nodeUrl('',off));
    const el=document.createElement('div');
    el.innerHTML=renderRow({kind:'dir',name:'',path:'',title:'目录',n:0});
    const nodeEl=el.firstElementChild;
    nodeEl.classList.add('open');
    tree.appendChild(nodeEl);
    ensureChildren(nodeEl);                       // 子层复用同一条 tree 流
    dataStream.onStreamUpdate(st,s=>{
      const root=s.head&&s.head.root;
      if(!root) return;
      const label=nodeEl.querySelector(':scope > .tnode-row .tlabel');
      label.textContent=root.title||'根目录';
      label.title=root.title||'';
    });
    selection.updateCount();
    return nodeEl;
  }

  /* 展开某节点的子层：唯一入口（缓存键天然做 in-flight 去重） */
  function ensureChildren(nodeEl){
    const path=nodeEl.dataset.path||'';
    const chBox=nodeEl.querySelector('.children');
    if(!chBox) return null;
    const old=TREE_FEEDS.get(path);
    if(old){ if(old.box()===chBox) return old; dataStream.dropFeed(old); }
    chBox.dataset.loaded='1';
    const feed=dataStream.makeFeed({
      key:dataStream.nodeFeedKey(path),
      box:()=>chBox,
      root:()=>$('tree'),
      row:renderRow,
      onBatch:scope=>{ counts.watchTree(scope); },
    });
    if(feed) TREE_FEEDS.set(path,feed);
    dataStream.ensureNodeStream(dataStream.nodeFeedKey(path),
                                off=>dataStream.nodeUrl(path,off));
    return feed;
  }

  function toggleNode(el){
    const open=el.classList.toggle('open');
    if(open) ensureChildren(el);
  }

  function findTreeNode(path){
    const all=document.querySelectorAll('#tree .tnode');
    for(const n of all){ if((n.dataset.path||'')===path) return n; }
    return null;
  }

  function selectNode(el,path,kind){
    document.querySelectorAll('#tree .tnode.sel').forEach(n=>n.classList.remove('sel'));
    el.classList.add('sel');
    curSel={path,kind};
    if(kind==='md'){ el.scrollIntoView({block:'nearest'}); }
  }

  function onRowClick(row, handlers){
    const node=row.parentElement;
    const path=node.dataset.path, kind=node.dataset.kind;
    selectNode(node,path,kind);
    if(kind==='dir') handlers.openDir(path); else handlers.openChapter(path);
  }

  /* 勾选不再递归 DOM：勾父目录 = 代表其全部篇章（服务端 collect 展开） */
  function onCheck(cb){
    const path=cb.dataset.path, kind=cb.dataset.kind;
    if(cb.checked) selection.set(path,{path,kind});
    else selection.remove(path);
    selection.updateCount();
  }

  /* 左右联动：左侧逐级展开到 path 并高亮（内容变更时刷新父层） */
  async function revealInTree(path, signal){
    const parts=String(path||'').split('/').filter(Boolean);
    const tree=$('tree');
    let node=tree.querySelector(':scope > .tnode');
    if(!node) return;
    for(let i=0;i<parts.length;i++){
      if(signal&&signal.aborted) return;
      const want=parts.slice(0,i+1).join('/');
      node.classList.add('open');
      const next=await ensureChildNode(node,want,signal);
      if(!next) return;
      node=next;
    }
    if(node.classList.contains('sel')) return;
    selectNode(node,node.dataset.path||'',node.dataset.kind||'dir');
  }

  /* 等某层的子条目流里出现 childPath（必要时把已收条目渲染出来） */
  async function ensureChildNode(nodeEl,childPath,signal){
    const pPath=nodeEl.dataset.path||'';
    const key=dataStream.nodeFeedKey(pPath);
    const st=dataStream.ensureNodeStream(key,off=>dataStream.nodeUrl(pPath,off));
    const feed=TREE_FEEDS.get(pPath)||ensureChildren(nodeEl);
    for(let i=0;i<400;i++){
      if(signal&&signal.aborted) return null;
      const idx=st.items.findIndex(x=>x.path===childPath);
      if(idx>=0){
        // 补渲染到目标：直接把 shown 跳到 idx+1 会**漏掉前面的条目**（左侧树
        // 只剩目标之后的章节），这里按批补齐，逐批让出一帧免得卡住界面。
        while(feed&&feed.shown<idx+1&&feed.shown<st.items.length){
          dataStream.renderUpTo(feed,st,Math.min(idx+1,feed.shown+feed.batch));
          await nextFrame();
        }
        const hit=findTreeNode(childPath);
        if(hit) return hit;
      }
      if(st.error||(st.done&&idx<0)) return null;    // 本层没有这个子项
      await new Promise(r=>setTimeout(r,25));
    }
    return null;
  }

  function expandAll(){
    const roots=[...document.querySelectorAll('#tree > .tnode')];
    for(const n of roots){
      n.classList.add('open');
      ensureChildren(n);            // 子层由同一份缓存渲染（不重复取数）
    }
  }

  function collapseAll(){
    document.querySelectorAll('#tree .tnode').forEach(n=>n.classList.remove('open'));
  }

  function current(){ return curSel; }

  function releaseFeeds(){
    for(const f of [...TREE_FEEDS.values()]) dataStream.dropFeed(f);
    TREE_FEEDS.clear();
  }

  return { loadTree, ensureChildren, toggleNode, findTreeNode, selectNode,
           onRowClick, onCheck, revealInTree, expandAll, collapseAll,
           current, releaseFeeds };
}
