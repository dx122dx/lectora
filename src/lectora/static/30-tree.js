"use strict";
/* 目录树：面包屑、树渲染、树交互与选中态。 */

/* ---------------- 面包屑 ---------------- */
function buildCrumbHtml(chain){
  const items = [];
  let path = '';
  for (let i = 0; i < chain.length; i++) {
    const c = chain[i] || {};
    const title = c.title || c.name || '';
    if (!title) continue;
    if (i > 0 && c.name) path = path ? (path + '/' + c.name) : c.name;
    items.push(`<a href="#" class="crumb-link" data-crumb-path="${esc(path)}">${esc(title)}</a>`);
  }
  return items.join(' · ');
}

/* ---------------- 树渲染 ---------------- */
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
function normalizeTags(raw){
  if(raw===undefined||raw===null) return [];
  if(Array.isArray(raw)) return raw.map(x=>String(x).trim()).filter(Boolean);
  let s=String(raw).trim();
  if(!s) return [];
  if(s.startsWith("[") && s.endsWith("]")) s=s.slice(1,-1);
  return s.split(/[,，;；、]+/).map(x=>x.trim()).filter(Boolean);
}
function tagBadges(meta){
  if(!meta) return '';
  const items=normalizeTags(meta.tags);
  if(!items.length) return '';
  return `<span class="tag-list">`+
    items.map(t=>`<span class="tag-badge">${esc(t)}</span>`).join('')+`</span>`;
}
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

/* ---------------- 左侧目录树 ---------------- */
function loadTree(){
  const tree=$('tree');
  tree.innerHTML='';
  if(!watchTreeCounts) watchTreeCounts=makeCountWatcher('tree');
  const st=ensureNodeStream('tree',off=>nodeUrl('',off));
  const el=document.createElement('div');
  el.innerHTML=renderRow({kind:'dir',name:'',path:'',title:'目录',n:0});
  const nodeEl=el.firstElementChild;
  nodeEl.classList.add('open');
  tree.appendChild(nodeEl);
  ensureChildren(nodeEl);                       // 子层复用同一条 tree 流
  onStreamUpdate(st,s=>{
    const root=s.head&&s.head.root;
    if(!root) return;
    ROOT=root;
    const label=nodeEl.querySelector(':scope > .tnode-row .tlabel');
    label.textContent=root.title||'根目录';
    label.title=root.title||'';
  });
  updateSelCount();
  return nodeEl;
}

/* 展开某节点的子层：唯一入口（缓存键天然做 in-flight 去重） */
function ensureChildren(nodeEl){
  const path=nodeEl.dataset.path||'';
  const chBox=nodeEl.querySelector('.children');
  if(!chBox) return null;
  const old=TREE_FEEDS.get(path);
  if(old){ if(old.box()===chBox) return old; dropFeed(old); }
  chBox.dataset.loaded='1';
  const feed=makeFeed({
    key:nodeFeedKey(path),
    box:()=>chBox,
    root:()=>$('tree'),
    row:renderRow,
    onBatch:scope=>{ watchTreeCounts(scope); },
  });
  if(feed) TREE_FEEDS.set(path,feed);
  ensureNodeStream(nodeFeedKey(path),off=>nodeUrl(path,off));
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


function onRowClick(row){
  const node=row.parentElement;
  const path=node.dataset.path, kind=node.dataset.kind;
  selectNode(node,path,kind);
  if(kind==='dir'){ openDir(path); } else { openChapter(path); }
}
function selectNode(el,path,kind){
  document.querySelectorAll('#tree .tnode.sel').forEach(n=>n.classList.remove('sel'));
  el.classList.add('sel');
  curSel={path,kind};
  if(kind==='md'){ el.scrollIntoView({block:'nearest'}); }
}
/* 勾选不再递归 DOM：勾父目录 = 代表其全部篇章（服务端 collect 展开） */
function onCheck(cb){
  const path=cb.dataset.path, kind=cb.dataset.kind;
  if(cb.checked) selection.set(path,{path,kind});
  else selection.delete(path);
  updateSelCount();
}

/* 计数口径：共 N 篇（md 记 1；dir 由服务端递归统计后异步求和） */
let selSeq=0;
async function updateSelCount(){
  const seq=++selSeq;
  const items=[...selection.values()];
  const dirs=items.filter(x=>x.kind==='dir').map(x=>x.path);
  let n=items.length-dirs.length;
  paintSelCount(n);
  if(!dirs.length) return;
  try{
    const r=await apiFetch('/api/count?'
      +dirs.map(p=>'paths='+encodeURIComponent(p)).join('&'));
    const data=await r.json();
    if(seq!==selSeq) return;
    for(const p of dirs) n+=(data.counts&&data.counts[p])||0;
    paintSelCount(n);
  }catch(e){ /* 计数失败时保留即时值 */ }
}
function paintSelCount(n){
  $('sel-num').textContent=String(n);
  $('exp-n').textContent=String(n);
  $('btn-export').textContent=n>0?`导出 (${n} 篇)`:'导出';
}
