"use strict";
const $=id=>document.getElementById(id);

let ROOT=null, FORMATS=[], curSel={path:null,kind:null};
const selection=new Map();
let chapterSeq=0;

function esc(s){return String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));}

/* 构建标识（F12 控制台可见）：打印页面**实际加载**的 app.js 地址。
   index.html 里的脚本地址由服务端写成 /static/app.js?v=<mtime>，因此
   没有 ?v= 号 = 浏览器给的是旧缓存副本 → 直接提示硬刷新，不再靠猜。 */
const UI_SRC=(document.currentScript&&document.currentScript.src)||'';
console.info('[reader] ui build:',UI_SRC||'(inline)');
if(UI_SRC&&!/\?v=\d+/.test(UI_SRC))
  console.warn('[reader] 页面用的是旧缓存脚本（无 ?v= 版本号），请 Ctrl+Shift+R 硬刷新');

/* ==================== 阅读设置：换肤 / 字号 / 行距 ==================== */
const LS_APPEAR='lgqm.appearance';
const THEMES=[
  {id:'default', name:'米黄', a:'#f5f2ea', b:'#3b6ea5'},
  {id:'light',   name:'明亮', a:'#ffffff', b:'#2563eb'},
  {id:'green',   name:'护眼', a:'#d9e8d2', b:'#3f7a3a'},
  {id:'dark',    name:'暗黑', a:'#1e2126', b:'#6ea8fe'},
];
const FS_MIN=12, FS_MAX=32, FS_DEFAULT=16;
const LH_DEFAULT=1.9;

const APPEAR=(function(){
  const base={theme:'default', fs:FS_DEFAULT, lh:LH_DEFAULT, wide:false};
  try{
    const saved=JSON.parse(localStorage.getItem(LS_APPEAR)||'{}');
    if(saved && typeof saved==='object') Object.assign(base, saved);
  }catch(e){}
  base.fs=Math.min(FS_MAX, Math.max(FS_MIN, parseInt(base.fs,10)||FS_DEFAULT));
  base.lh=Math.min(2.6, Math.max(1.2, parseFloat(base.lh)||LH_DEFAULT));
  base.wide=!!base.wide;
  if(!THEMES.some(t=>t.id===base.theme)) base.theme='default';
  return base;
})();

function saveAppear(){
  try{ localStorage.setItem(LS_APPEAR, JSON.stringify(APPEAR)); }catch(e){}
}

function applyAppear(){
  const r=document.documentElement;
  r.setAttribute('data-theme', APPEAR.theme);
  r.style.setProperty('--reader-fs', APPEAR.fs+'px');
  r.style.setProperty('--reader-lh', String(APPEAR.lh));
  document.body.classList.toggle('wide', !!APPEAR.wide);

  document.querySelectorAll('#ap-themes .ap-sw').forEach(b=>{
    b.classList.toggle('on', b.dataset.themeId===APPEAR.theme);
  });
  $('ap-wide-off').classList.toggle('on', !APPEAR.wide);
  $('ap-wide-on').classList.toggle('on', !!APPEAR.wide);
  $('ap-fs-val').textContent=APPEAR.fs;
  $('ap-fs-dec').disabled=(APPEAR.fs<=FS_MIN);
  $('ap-fs-inc').disabled=(APPEAR.fs>=FS_MAX);
  $('ap-lh').value=APPEAR.lh;
  $('ap-lh-val').textContent=Number(APPEAR.lh).toFixed(1);
  saveAppear();
}

function changeFs(delta){
  APPEAR.fs=Math.min(FS_MAX, Math.max(FS_MIN, APPEAR.fs+delta));
  applyAppear();
}

function buildAppearPanel(){
  $('ap-themes').innerHTML=THEMES.map(t=>
    `<button class="ap-sw" data-theme-id="${t.id}" title="${t.name}" `+
    `style="background:linear-gradient(135deg, ${t.a} 0 50%, ${t.b} 50% 100%)"></button>`
  ).join('');
  applyAppear();
}

function initAppearEvents(){
  $('ap-themes').addEventListener('click', e=>{
    const b=e.target.closest('.ap-sw');
    if(!b) return;
    APPEAR.theme=b.dataset.themeId;
    applyAppear();
  });
  $('ap-fs-dec').addEventListener('click', ()=>changeFs(-1));
  $('ap-fs-inc').addEventListener('click', ()=>changeFs(1));
  $('ap-fs-reset').addEventListener('click', ()=>{
    APPEAR.fs=FS_DEFAULT; APPEAR.lh=LH_DEFAULT; applyAppear();
  });
  $('ap-lh').addEventListener('input', e=>{
    APPEAR.lh=Math.min(2.6, Math.max(1.2, parseFloat(e.target.value)||LH_DEFAULT));
    applyAppear();
  });
  $('ap-wide-off').addEventListener('click', ()=>{ APPEAR.wide=false; applyAppear(); });
  $('ap-wide-on').addEventListener('click', ()=>{ APPEAR.wide=true; applyAppear(); });

  const panel=$('appear-panel');
  $('btn-appear').addEventListener('click', e=>{
    e.stopPropagation();
    panel.classList.toggle('show');
    if(panel.classList.contains('show')) closeAuthPanel();   // 两个面板互斥
  });
  document.addEventListener('click', e=>{
    if(!panel.classList.contains('show')) return;
    if(e.target.closest('#appear-panel') || e.target.closest('#btn-appear')) return;
    panel.classList.remove('show');
  });
  document.addEventListener('keydown', e=>{
    if(e.key==='Escape') panel.classList.remove('show');
  });

  document.addEventListener('keydown', e=>{
    if(!(e.ctrlKey||e.metaKey)) return;
    if(e.key==='=' || e.key==='+'){ e.preventDefault(); changeFs(1); }
    else if(e.key==='-' || e.key==='_'){ e.preventDefault(); changeFs(-1); }
    else if(e.key==='0'){
      e.preventDefault();
      APPEAR.fs=FS_DEFAULT; APPEAR.lh=LH_DEFAULT; applyAppear();
    }
  });
}

/* ---------------- 侧边栏拖动（拖窄自动隐藏）+ 显示（小屏为抽屉） ---------------- */
const SIDE_HIDE_AT = 110;      // 松手时宽度小于它 → 自动隐藏
function isNarrow(){ return window.matchMedia('(max-width:900px)').matches; }
function closeSideIfNarrow(){
  if(isNarrow()) document.body.classList.add('side-hidden');
}

(function(){
  const side = $('side');
  const resizer = $('side-resizer');
  const mask = $('side-mask');
  let dragging = false;
  let lastW = side.offsetWidth || 340;   // 上次有效宽度（隐藏后由 ▶ 目录 恢复时用）

  resizer.addEventListener('mousedown', e => {
    dragging = true;
    resizer.classList.add('dragging');
    document.body.style.cursor = 'col-resize';
    document.body.style.userSelect = 'none';
    e.preventDefault();
  });
  document.addEventListener('mousemove', e => {
    if (!dragging) return;
    const w = Math.max(0, Math.min(640, e.clientX));
    side.style.width = w + 'px';
    side.classList.toggle('will-hide', w < SIDE_HIDE_AT);   // 拖到阈值内：预览"将隐藏"
  });
  document.addEventListener('mouseup', () => {
    if (!dragging) return;
    dragging = false;
    resizer.classList.remove('dragging');
    document.body.style.cursor = '';
    document.body.style.userSelect = '';
    const w = side.offsetWidth;
    side.classList.remove('will-hide');
    if (w < SIDE_HIDE_AT) {
      side.style.width = lastW + 'px';      // 恢复原宽度，供 ▶ 目录 再次展开
      document.body.classList.add('side-hidden');
    } else {
      lastW = w;
    }
  });
  $('btn-side-show').addEventListener('click', () => {
    document.body.classList.remove('side-hidden');
  });

  // 小屏抽屉：点遮罩关闭；跨断点自动同步（窄屏默认收起）
  mask.addEventListener('click', () => document.body.classList.add('side-hidden'));
  const mq = window.matchMedia('(max-width:900px)');
  const syncNarrow = () => {
    if (mq.matches) document.body.classList.add('side-hidden');
    else document.body.classList.remove('side-hidden');
  };
  syncNarrow();
  if (mq.addEventListener) mq.addEventListener('change', syncNarrow);
  else if (mq.addListener) mq.addListener(syncNarrow);
})();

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
/* ==================== 流式列表：数据泵 + 订阅式渲染 ==================== */
/* 同一目录 / 同一次搜索只开一条 NDJSON 流：数据泵把流吃进缓存，视图（左树子层 /
   中央目录页 / 搜索结果）从同一份缓存按需分批渲染（滚动哨兵触发下一批）。
   断线 / 失败 → 「点击重试」，按已收条数（offset）续传。 */
const NODE_CACHE=new Map();     // key → {items,total,head,done,error,running,subs,build}
const FEEDS=new Set();          // 活跃视图（待渲染）
const FEED_IO=new Map();        // 滚动容器 → IntersectionObserver
const TREE_FEEDS=new Map();     // 节点 path → 子层 feed
const FEED_BATCH=80;
let feedTick=0;

function nodeFeedKey(path){ return path?'node:'+path:'tree'; }
/* 根目录走 /api/tree（首行带 root），其余走 /api/node；offset 都是**第一个**
   查询参数，拼接时必须用 `?`（曾写成 `&`，根目录流 404 → 一直"加载失败"）。 */
function nodeUrl(path,off){
  return path
    ? '/api/node?path='+encodeURIComponent(path)+'&offset='+off
    : '/api/tree?offset='+off;
}

/* 增量读 NDJSON：按行 JSON.parse；error 行 → 抛错（调用方按失败处理） */
async function streamRows(url,cb){
  const r=await apiFetch(url);
  if(!r.ok){
    let msg='HTTP '+r.status;
    try{ const d=await r.json(); if(d&&d.error) msg=d.error; }catch(e){}
    throw new Error(msg);
  }
  if(!r.body||!r.body.getReader)
    throw new Error('浏览器不支持流式读取，请强刷页面');
  const reader=r.body.getReader(), dec=new TextDecoder('utf-8');
  let buf='';
  for(;;){
    const rd=await reader.read();
    if(rd.done) break;
    buf+=dec.decode(rd.value,{stream:true});
    let nl;
    while((nl=buf.indexOf('\n'))>=0){
      const raw=buf.slice(0,nl).trim();
      buf=buf.slice(nl+1);
      if(!raw) continue;
      let obj;
      try{ obj=JSON.parse(raw); }catch(e){ throw new Error('流数据解析失败'); }
      if(typeof obj.error==='string') throw new Error(obj.error);
      if(obj.done) continue;
      if(obj.total!==undefined||obj.root!==undefined){ cb.onHead&&cb.onHead(obj); continue; }
      cb.onItem&&cb.onItem(obj);
    }
  }
}

function ensureNodeStream(key,build){
  let st=NODE_CACHE.get(key);
  if(!st){
    st={key,items:[],total:0,head:null,done:false,error:null,running:false,
        subs:new Set(),build};
    NODE_CACHE.set(key,st);
  }else if(build){ st.build=build; }
  if(!st.done&&!st.running) pumpStream(st);
  return st;
}

function pumpStream(st){
  st.running=true; st.error=null;
  streamRows(st.build(st.items.length),{
    onHead:h=>{ st.head=h; if(typeof h.total==='number') st.total=h.total; notifyStream(st); },
    onItem:it=>{ st.items.push(it); notifyStream(st); },
  }).then(()=>{ st.done=true; st.running=false; notifyStream(st); })
    .catch(e=>{ st.running=false; st.error=(e&&e.message)||String(e); notifyStream(st); });
}

function notifyStream(st){
  for(const fn of [...st.subs]){ try{ fn(st); }catch(e){} }
  notifyFeed();
}

function onStreamUpdate(st,fn){
  st.subs.add(fn);
  if(st.head||st.done||st.error) fn(st);
  return ()=>{ st.subs.delete(fn); };
}

function notifyFeed(){ if(!feedTick) feedTick=requestAnimationFrame(flushFeeds); }

function flushFeeds(){
  feedTick=0;
  for(const f of [...FEEDS]){ try{ renderFeed(f); }catch(e){} }
}

function feedObserver(root){
  let io=FEED_IO.get(root);
  if(!io){
    io=new IntersectionObserver(es=>{
      for(const e of es){ if(e.isIntersecting) notifyFeed(); }
    },{root,rootMargin:'400px 0px'});
    FEED_IO.set(root,io);
  }
  return io;
}

function isVisible(el){ return !!el.offsetParent&&el.getClientRects().length>0; }
function inRange(el,root){
  const r=el.getBoundingClientRect(), rr=root.getBoundingClientRect();
  return r.top<=rr.bottom+400&&r.bottom>=rr.top-400;
}

/* 一个列表视图：容器由 feed 全权接管（先清空，末尾常驻哨兵元素） */
function makeFeed(opts){
  const box=opts.box();
  if(!box) return null;
  box.innerHTML='';
  const el=document.createElement('div');
  el.className='feed-more';
  const f={key:opts.key,box:opts.box,root:opts.root,row:opts.row,
           batch:opts.batch||FEED_BATCH,onBatch:opts.onBatch||null,
           onProgress:opts.onProgress||null,shown:0,send:el};
  box.appendChild(el);
  el.addEventListener('click',e=>{
    if(!e.target.closest('.feed-retry')) return;
    const cur=NODE_CACHE.get(f.key);
    if(cur&&cur.error){ cur.error=null; pumpStream(cur); }
  });
  feedObserver(opts.root()).observe(el);
  FEEDS.add(f);
  notifyFeed();
  return f;
}

function dropFeed(f){
  if(!f||!FEEDS.has(f)) return;
  FEEDS.delete(f);
  try{ feedObserver(f.root()).unobserve(f.send); }catch(e){}
  if(f.send) f.send.remove();
}

/* 把已收条目补渲染到 end（按批推进，逐批回调计数） */
function renderUpTo(f,st,end){
  const box=f.box();
  if(!box||!box.isConnected) return;
  while(f.shown<end&&f.shown<st.items.length){
    const stop=Math.min(end,f.shown+f.batch);
    let html='';
    for(let i=f.shown;i<stop;i++) html+=f.row(st.items[i]);
    f.send.insertAdjacentHTML('beforebegin',html);
    f.shown=stop;
    if(f.onBatch) f.onBatch(box);
  }
}

function renderFeed(f){
  const st=NODE_CACHE.get(f.key);
  const box=f.box();
  if(!st||!box||!box.isConnected){ dropFeed(f); return; }
  if(f.shown<st.items.length&&isVisible(box)){
    renderUpTo(f,st,Math.min(st.items.length,f.shown+f.batch));
    if(f.onProgress) f.onProgress(st);
  }
  paintSentinel(f,st);
  if(f.shown<st.items.length&&inRange(f.send,f.root())) notifyFeed();
}

function paintSentinel(f,st){
  const el=f.send;
  if(!el||!el.isConnected) return;
  if(st.error&&!st.running){
    el.style.display='';
    // 未授权不是「加载失败」：引导去申请授权（点击后走同一条重试入口）
    const need=String(st.error).indexOf('未授权')>=0;
    const label=need?'需要授权，点击申请':'加载失败，点击重试';
    const btn=el.querySelector('.feed-retry');
    if(!btn||btn.textContent!==label)
      el.innerHTML='<button class="more-btn feed-retry">'+label+'</button>';
    return;
  }
  if(f.shown>=st.items.length&&st.done){ el.style.display='none'; el.textContent=''; return; }
  el.style.display='';
  el.textContent=f.shown<st.items.length?'…':'正在加载…';
}

/* ---------------- 目录计数：懒求值（进入视口才算）+ 节点级缓存 ---------------- */
const COUNT_SEEN=new Set();     // 已请求过的 path（失败会撤回以便重试）
const COUNT_PENDING=new Set();  // 待批量请求
const COUNT_EL=new Map();       // path → Set<元素>
let countTimer=0, watchTreeCounts=null, watchMainCounts=null;

function makeCountWatcher(rootId){
  const io=new IntersectionObserver(es=>{
    for(const e of es){
      if(!e.isIntersecting) continue;
      io.unobserve(e.target);
      const p=e.target.getAttribute('data-path');
      if(p===null||COUNT_SEEN.has(p)) continue;
      COUNT_SEEN.add(p);
      COUNT_PENDING.add(p);
    }
    if(COUNT_PENDING.size) scheduleCounts();
  },{root:$(rootId),rootMargin:'220px 0px'});
  return function watch(scope){
    scope.querySelectorAll('[data-count="pending"]').forEach(el=>{
      const p=el.getAttribute('data-path');
      if(p===null) return;
      let set=COUNT_EL.get(p);
      if(!set){ set=new Set(); COUNT_EL.set(p,set); }
      set.add(el);
      io.observe(el);
    });
  };
}

function scheduleCounts(){
  if(countTimer) return;
  countTimer=setTimeout(flushCounts,120);
}

async function flushCounts(){
  countTimer=0;
  const paths=[...COUNT_PENDING]; COUNT_PENDING.clear();
  if(!paths.length) return;
  try{
    const r=await apiFetch('/api/count?'
      +paths.map(p=>'paths='+encodeURIComponent(p)).join('&'));
    const data=await r.json();
    for(const p of paths){
      const c=data.counts?.[p];
      if(c===undefined||c===null){ COUNT_SEEN.delete(p); continue; }
      const set=COUNT_EL.get(p);
      if(set) for(const el of set){
        el.textContent=el.classList.contains('di-meta')?`${c} 篇`:String(c);
        el.dataset.count=String(c);
      }
      COUNT_EL.delete(p);
    }
  }catch(e){
    for(const p of paths) COUNT_SEEN.delete(p);      // 失败允许重试
  }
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

/* 内容变化后重建某节点的子层（打开章节时刷新其父层） */
function refreshTreeNode(path){
  const parent=path.includes('/')?path.slice(0,path.lastIndexOf('/')):'';
  NODE_CACHE.delete(nodeFeedKey(parent));
  const f=TREE_FEEDS.get(parent);
  if(f){ dropFeed(f); TREE_FEEDS.delete(parent); }
  const node=findTreeNode(parent);
  if(!node) return;
  node.classList.add('open');
  ensureChildren(node);
}

$('tree').addEventListener('click', e=>{
  if(e.target.closest('.selbox')) return;
  const twist=e.target.closest('.twist');
  if(twist && !twist.classList.contains('leaf')){
    toggleNode(twist.closest('.tnode'));
    return;
  }
  const row=e.target.closest('.tnode-row');
  if(row){ onRowClick(row); }
});
$('tree').addEventListener('change', e=>{
  const cb=e.target.closest('.selbox');
  if(cb) onCheck(cb);
});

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

/* ---------------- 阅读区加载提示 ---------------- */
function ensureLoadingBar(text){
  const rd=$('reader');
  let bar=rd.querySelector('.loading-bar');
  if(!bar){
    bar=document.createElement('div');
    bar.className='loading-bar';
    rd.insertBefore(bar, rd.firstChild);
  }
  bar.textContent=text||'正在加载…';
  return bar;
}

/* ---------------- 章节阅读（含延迟加载进度轮询） ---------------- */

/* 服务端返回 loading（占位符加载未完成）时：等它跑完再取一次。 */
async function waitLoadDone(path,seq){
  for(;;){
    if(seq!==chapterSeq) return;
    try{
      const s=await (await apiFetch('/api/task?kind=placeholder&key='
                                    +encodeURIComponent(path))).json();
      if(s.state!=='running') return;
      let msg=s.message||s.phase||'处理中…';
      let prog=s.total>0?`  ${s.done}/${s.total}`:'';
      ensureLoadingBar(`正在加载：${msg}${prog}`);
    }catch(e){ return; }
    await new Promise(r=>setTimeout(r,400));
  }
}

async function openChapter(path){
  const seq=++chapterSeq;
  const rd=$('reader');
  ensureLoadingBar('正在加载章节…');
  rd.classList.remove('loading-error');
  rd.classList.add('loading');

  // 轮询进度：请求返回前一直刷
  let stopPoll=false;
  const pollLoop=(async()=>{
    while(!stopPoll && seq===chapterSeq){
      try{
        const s=await (await apiFetch('/api/task?kind=placeholder&key='
                                      +encodeURIComponent(path))).json();
        if(stopPoll || seq!==chapterSeq) return;
        if(s.state==='running'){
          const bar=rd.querySelector('.loading-bar');
          if(bar){
            let msg=s.message||'';
            if(!msg && s.phase) msg=s.phase;
            let prog='';
            if(s.total>0) prog=`  ${s.done}/${s.total}`;
            bar.textContent=`正在加载：${msg||'处理中…'}${prog}`;
          }
        }
      }catch(e){}
      await new Promise(r=>setTimeout(r,400));
    }
  })();

  try{
    const r=await apiFetch('/api/chapter?path='+encodeURIComponent(path));
    stopPoll=true;
    if(seq!==chapterSeq) return;
    if(!r.ok){
      rd.classList.remove('loading');
      rd.innerHTML=`<div class="empty">章节加载失败（${r.status}）</div>`;
      return;
    }
    let c=await r.json();
    if(seq!==chapterSeq) return;

    // 服务端未阻塞：占位符还在加载 → 等完成后重取一次（首屏不再卡住）
    while(c.state==='loading'){
      await waitLoadDone(path,seq);
      if(seq!==chapterSeq) return;
      c=await (await apiFetch('/api/chapter?path='+encodeURIComponent(path))).json();
      if(seq!==chapterSeq) return;
    }

    // 查最终状态：延迟加载失败时显示横幅
    let loadError=null;
    try{
      const s=await (await apiFetch('/api/task?kind=placeholder&key='
                                    +encodeURIComponent(path))).json();
      if(s.state==='error') loadError=s.error||s.message||'加载失败';
    }catch(e){}

    rd.classList.remove('loading');

    // 目录：由「目录自身内容（已取回）」+「子条目流」两路渲染
    if(c.is_dir){ renderDirPage(path,c); return; }

    const crumb=buildCrumbHtml(c.chain||[]);
    const navPrev=c.prev
      ?`<a class="nav-btn" href="#" data-nav="${esc(c.prev)}">← 上一章</a>`
      :`<span class="nav-btn disabled">← 无</span>`;
    const navNext=c.next
      ?`<a class="nav-btn" href="#" data-nav="${esc(c.next)}">下一章 →</a>`
      :`<span class="nav-btn disabled">无 →</span>`;

    const banner=loadError
      ?`<div class="load-error-banner">
           <b>⚠ 延迟加载失败</b>
           <span>${esc(loadError)}</span>
           <button id="btn-retry-load">重试</button>
         </div>`
      :'';

    rd.innerHTML=`
      ${banner}
      <div class="ch-crumb">${crumb}</div>
      <div class="ch-head">
        <h1>${esc(c.title)}</h1>
        <div class="ch-meta">
          <span class="badge-big">${esc(c.name)}</span>
          <span>${esc(c.author||'佚名')}</span>
          <span>· 第 ${c.index}/${c.total} 篇</span>
        </div>
      </div>
      <div class="ch-body">${c.html}</div>
      <div class="ch-nav"><span>${navPrev}</span><span>${navNext}</span></div>`;

    const retry=rd.querySelector('#btn-retry-load');
    if(retry) retry.addEventListener('click',()=>openChapter(path));

    rd.querySelectorAll('.ch-nav a[data-nav]').forEach(a=>{
      a.addEventListener('click',e=>{e.preventDefault();openChapter(a.dataset.nav);});
    });
    rd.querySelectorAll('.ch-body img').forEach(im=>{
      im.addEventListener('error',function(){
        const sp=document.createElement('span');
        sp.className='img-missing'; sp.textContent='🖼 图片加载失败';
        this.replaceWith(sp);
      },{once:true});
    });
    $('main').scrollTop=0;
    closeSideIfNarrow();
    revealInTree(path);                      // 左右联动：左侧定位并高亮
  }catch(err){
    stopPoll=true;
    if(seq===chapterSeq){
      rd.classList.remove('loading');
      rd.innerHTML=`<div class="empty">加载失败：${esc(err.message||err)}</div>`;
    }
  }
}

/* 左右联动：左侧逐级展开到 path 并高亮（内容变更时刷新父层） */
async function revealInTree(path){
  const parts=String(path||'').split('/').filter(Boolean);
  const tree=$('tree');
  let node=tree.querySelector(':scope > .tnode');
  if(!node) return;
  for(let i=0;i<parts.length;i++){
    const want=parts.slice(0,i+1).join('/');
    node.classList.add('open');
    const next=await ensureChildNode(node,want);
    if(!next) return;
    node=next;
  }
  if(node.classList.contains('sel')) return;
  selectNode(node,node.dataset.path||'',node.dataset.kind||'dir');
}

/* 等某层的子条目流里出现 childPath（必要时把已收条目渲染出来） */
async function ensureChildNode(nodeEl,childPath){
  const pPath=nodeEl.dataset.path||'';
  const key=nodeFeedKey(pPath);
  const st=ensureNodeStream(key,off=>nodeUrl(pPath,off));
  const feed=TREE_FEEDS.get(pPath)||ensureChildren(nodeEl);
  for(let i=0;i<400;i++){
    const idx=st.items.findIndex(x=>x.path===childPath);
    if(idx>=0){
      // 补渲染到目标：直接把 shown 跳到 idx+1 会**漏掉前面的条目**（左侧树
      // 只剩目标之后的章节），这里按批补齐，逐批让出一帧免得卡住界面。
      while(feed&&feed.shown<idx+1&&feed.shown<st.items.length){
        renderUpTo(feed,st,Math.min(idx+1,feed.shown+feed.batch));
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

function nextFrame(){ return new Promise(r=>requestAnimationFrame(()=>r())); }

/* ---------------- 目录页（自身内容 + 子条目流 两路） ---------------- */
function dirItemRow(c){
  const meta=(c.kind==='dir')
    ?(c.n?`<span class="di-meta">${c.n} 篇</span>`
         :`<span class="di-meta" data-count="pending" data-path="${esc(c.path)}">…</span>`)
    :'';
  return `<div class="dir-item" data-path="${esc(c.path)}" data-kind="${c.kind}">
    <span class="b2">${esc(c.name)}</span>
    <span class="di-title" title="${esc(c.title||'')}">${esc(c.title||'')}</span>${tagBadges(c.meta)}${meta}</div>`;
}
function searchItemRow(c){
  const crumb=(c.chain||[]).map(x=>esc(x.title||x.name)).filter(Boolean).join(' · ');
  return `<div class="dir-item" data-path="${esc(c.path)}" data-kind="md">
    <span class="di-crumb" title="${crumb}">${crumb}</span>
    <span class="di-title" title="${esc(c.title||'')}">${esc(c.title||'')}</span>${tagBadges(c.meta)}</div>`;
}

async function openDir(path){
  const seq=++chapterSeq;
  const rd=$('reader');
  ensureLoadingBar('正在加载目录…');
  rd.classList.remove('loading-error');
  rd.classList.add('loading');
  try{
    const r=await apiFetch('/api/chapter?path='+encodeURIComponent(path));
    if(seq!==chapterSeq) return;
    if(!r.ok){
      const d=await r.json().catch(()=>({}));
      rd.classList.remove('loading');
      rd.innerHTML=`<div class="empty">${esc(d.error||'目录加载失败')}</div>`;
      return;
    }
    let c=await r.json();
    if(seq!==chapterSeq) return;
    while(c.state==='loading'){                     // 占位符目录：等它跑完
      await waitLoadDone(path,seq);
      if(seq!==chapterSeq) return;
      c=await (await apiFetch('/api/chapter?path='+encodeURIComponent(path))).json();
      if(seq!==chapterSeq) return;
    }
    renderDirPage(path,c);
  }catch(err){
    if(seq===chapterSeq){
      rd.classList.remove('loading');
      rd.innerHTML=`<div class="empty">加载失败：${esc(err.message||err)}</div>`;
    }
  }
}

/* 目录页正文（标题 / 描述 / 面包屑 / 卷正文）与子条目流互不阻塞 */
function renderDirPage(path,c){
  const rd=$('reader');
  rd.classList.remove('loading');
  if(!watchMainCounts) watchMainCounts=makeCountWatcher('main');
  const key=nodeFeedKey(path);
  const st=ensureNodeStream(key,off=>nodeUrl(path,off));
  rd.innerHTML=`
    <div class="ch-crumb">${buildCrumbHtml(c.chain||[])}</div>
    <div class="ch-head">
      <h1>${esc(c.title)}</h1>
      <div class="ch-meta"><span>${esc(c.description||'')}</span>
        <span class="dir-total">…</span></div>
    </div>
    ${c.html?`<div class="ch-body dir-index">${c.html}</div>`:''}
    <div class="dir-list">
      <div class="dir-list-head">子项目</div>
      <div class="dir-items"></div>
    </div>`;
  const items=rd.querySelector('.dir-items');
  const totalEl=rd.querySelector('.dir-total');
  const paintTotal=s=>{ if(s.head||s.total) totalEl.textContent=`· 共 ${s.total} 项`; };
  makeFeed({
    key,
    box:()=>items,
    root:()=>$('main'),
    row:dirItemRow,
    onBatch:scope=>{ watchMainCounts(scope); },
    onProgress:paintTotal,
  });
  paintTotal(st);
  $('main').scrollTop=0;
  closeSideIfNarrow();
  revealInTree(path);
}

/* ---------------- 搜索（同一条流：结果逐条浮现 + 哨兵续载） ---------------- */
async function doSearch(){
  const q=$('search-input').value.trim();
  if(!q) return;
  const seq=++chapterSeq;
  const rd=$('reader');
  ensureLoadingBar('正在搜索…');
  rd.classList.remove('loading-error');
  rd.classList.add('loading');
  const st=ensureNodeStream('search:'+q,off=>
    '/api/search?q='+encodeURIComponent(q)+'&offset='+off);
  await waitStreamHead(st);
  if(seq!==chapterSeq) return;
  rd.classList.remove('loading');
  if(st.error||!st.head){
    rd.innerHTML=`<div class="empty">搜索失败：${esc(st.error||'未知错误')}</div>`;
    return;
  }
  renderSearch(q);
}

function waitStreamHead(st){
  if(st.head||st.error||st.done) return Promise.resolve(st);
  return new Promise(resolve=>{
    const off=onStreamUpdate(st,s=>{
      if(s.head||s.error||s.done){ off(); resolve(s); }
    });
  });
}

function renderSearch(q){
  const rd=$('reader');
  const key='search:'+q;
  rd.innerHTML=`
    <div class="ch-crumb">搜索：<b>${esc(q)}</b> · <span id="search-total">…</span></div>
    <div class="dir-list">
      <div class="dir-list-head">结果</div>
      <div class="dir-items"></div>
    </div>`;
  const items=rd.querySelector('.dir-items');
  const totalEl=rd.querySelector('#search-total');
  const paint=s=>{ if(s.head||s.total) totalEl.textContent=`共 ${s.total} 条结果`; };
  makeFeed({key,box:()=>items,root:()=>$('main'),row:searchItemRow,onProgress:paint});
  paint(ensureNodeStream(key));
  $('main').scrollTop=0;
}

/* ---------------- 阅读区委托 ---------------- */
$('main').addEventListener('click', e=>{
  const crumb=e.target.closest('.crumb-link');
  if(crumb){ e.preventDefault(); openDir(crumb.dataset.crumbPath||''); return; }

  const vfsLink=e.target.closest('a[data-vfs-path]');
  if(vfsLink){
    e.preventDefault();
    const p=vfsLink.dataset.vfsPath;
    const k=vfsLink.dataset.vfsKind;
    if(k==='dir') openDir(p); else openChapter(p);
    return;
  }

  const item=e.target.closest('.dir-item');
  if(item){
    item.dataset.kind==='dir'?openDir(item.dataset.path):openChapter(item.dataset.path);
    return;
  }
});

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

/* ---------------- 授权（首次访问） ---------------- */

/* 统一请求包装：数据端点返回 401 就走授权确认流程（单飞），
   拿到授权后自动重试一次原请求。
   前端不做任何"是否授权"的判断 —— 那是服务端 resolve 的事，
   这里只把 401 翻译成"去申请一次"。 */
async function apiFetch(url,opts){
  const r=await fetch(url,opts);
  if(r.status!==401) return r;
  const ok=await ensureAuth();
  if(!ok) throw new Error('未授权：请先在授权面板申请');
  return fetch(url,opts);
}

async function authCheck(){
  try{
    const r=await fetch('/api/auth/check');
    if(!r.ok) return false;
    const d=await r.json();
    return !!d.authed;
  }catch(e){ return false; }
}

/* 权限组菜单：后端（config.json 的 server.auth.groups）是唯一真相；
   拿不到就是空面板（提交会被后端按未知组名拒绝），前端不做兜底定义。 */
let AUTH_GROUPS=[];

/* 客户端标识：仅作服务端「同一客户端只问一次」的询问分组键（非授权因子）。 */
const CLIENT_ID=(function(){
  try{
    const a=new Uint8Array(8);
    if(window.crypto&&crypto.getRandomValues) crypto.getRandomValues(a);
    else for(let i=0;i<a.length;i++) a[i]=Math.floor(Math.random()*256);
    return [...a].map(b=>b.toString(16).padStart(2,'0')).join('');
  }catch(e){ return 'c'+Math.random().toString(16).slice(2); }
})();

/* 人工核对码：位数由服务端 config 的 server.auth.asking-code.length 决定
   （0 = 不使用核对码）。浏览器窗口**始终**显示；打开面板时生成、同一面板内
   重试沿用（重新打开重新生成）。 */
let AUTH_CODE='';
let AUTH_CODE_LEN=6;
/* 位数上限（与服务端 ASKING_CODE_MAX_LEN 一致）：服务端给的值一律先夹紧
   再用 —— 直接 `new Uint8Array(n)` 会被离谱的值打成 RangeError，
   表现为「面板打开了但权限组空白」（真实踩过：length=1145141919810）。 */
const AUTH_CODE_MAX=64;
function genAuthCode(n){
  n=Math.max(0,Math.min(AUTH_CODE_MAX,Math.trunc(Number(n))||0));
  if(!n) return '';
  const a=new Uint8Array(n);
  try{
    if(window.crypto&&crypto.getRandomValues) crypto.getRandomValues(a);
    else for(let i=0;i<n;i++) a[i]=Math.floor(Math.random()*256);
  }catch(e){ for(let i=0;i<n;i++) a[i]=Math.floor(Math.random()*256); }
  let s='';
  for(let i=0;i<n;i++) s+=String(a[i]%10);
  return s;
}

async function loadAuthOptions(){
  try{
    const r=await fetch('/api/auth/permissions');
    if(!r.ok){
      AUTH_OPTIONS_ERR=`权限组菜单不可用（HTTP ${r.status}）——请确认服务端已启动`;
      console.warn('loadAuthOptions:',AUTH_OPTIONS_ERR);
      return;
    }
    const d=await r.json();
    if(Array.isArray(d.groups)) AUTH_GROUPS=d.groups;
    const ac=d.asking_code||{};
    if(typeof ac.length==='number'&&isFinite(ac.length)){
      const n=Math.trunc(ac.length);
      if(n>=0&&n<=AUTH_CODE_MAX) AUTH_CODE_LEN=n;
      else{
        AUTH_CODE_LEN=0;                 // 不合理 → 按「不使用核对码」处理
        console.warn('[reader] 服务端核对码位数不合理，已按不使用处理：',ac.length);
      }
    }
    AUTH_OPTIONS_ERR=AUTH_GROUPS.length
      ?'':'服务端未配置权限组（config.json → server.auth.groups）';
  }catch(e){
    AUTH_OPTIONS_ERR='权限组菜单请求失败：'+(e&&e.message?e.message:e);
    console.warn('loadAuthOptions:',AUTH_OPTIONS_ERR);
  }
}

/* 面板打开时拉菜单：服务端刚重启 / 网络抖动都只表现为列表为空，
   这里自动重试几次，成功后由调用方重渲染（失败时原因会显示在面板里）。 */
async function loadAuthOptionsRetry(tries){
  await loadAuthOptions();
  if(AUTH_GROUPS.length||tries<=1) return;
  await new Promise(r=>setTimeout(r,500));
  await loadAuthOptionsRetry(tries-1);
}

/* 单飞：首屏 tree / formats / chapter 会并发 401，只申请一次。 */
let _authPromise=null;
function ensureAuth(){
  if(!_authPromise) _authPromise=_ensureAuthOnce();
  return _authPromise;
}

async function _ensureAuthOnce(){
  try{
    if(await authCheck()) return true;
    await loadAuthOptions();
    return await openAuthPanel();     // 申请成功会刷新页面；关闭面板 = 放弃
  }finally{
    _authPromise=null;
  }
}

/* 当前授权摘要（query @self）：面板据此显示状态、决定撤销按钮是否可用 */
let AUTH_INFO={authorized:false};
async function loadAuthInfo(){
  try{
    const r=await fetch('/api/auth/info');
    AUTH_INFO=r.ok?await r.json():{authorized:false};
  }catch(e){ AUTH_INFO={authorized:false}; }
  renderAuthState();
  return AUTH_INFO;
}

/* 面板内的展示件一律容缺：任何单个节点缺失都不许影响其它节点（否则会
   表现为「面板打开了但内容空白」）。 */
function renderAuthState(){
  const ok=!!AUTH_INFO.authorized;
  const st=$('auth-state');
  if(st){
    st.textContent=ok?'已授权':'未授权';
    st.className=ok?'ok':'off';        // 徽标：绿 = 已授权 / 主题色 = 未授权
  }
  const btn=$('btn-auth');
  if(btn) btn.classList.toggle('need',!ok);
  const rv=$('auth-revoke');
  if(rv) rv.disabled=!ok;
  // 「立即续期」只在**当前 token 可续期**时可用（不可续时给出按钮标题说明）
  const rn=$('auth-renew');
  if(rn){
    const canRenew=ok&&!!(AUTH_INFO.renew&&AUTH_INFO.renew.allowed);
    rn.disabled=!canRenew;
    rn.title=canRenew?'':'当前授权不可续期（未授予续期 / 已过期 / 已达上限）';
  }
  const info=$('auth-info');
  if(info) info.innerHTML=ok?authInfoHtml():'尚未授权';
  checkAuthCoverage();               // 面板开着才跑（内部自查）
}

function fmtTs(ts){
  if(!ts) return '-';
  const d=new Date(ts*1000);
  if(isNaN(d.getTime())) return '-';
  const p=n=>String(n).padStart(2,'0');
  return `${d.getFullYear()}-${p(d.getMonth()+1)}-${p(d.getDate())} `
    +`${p(d.getHours())}:${p(d.getMinutes())}`;
}

/* 授权摘要（徽标行）：token 身份（悬停看 kind / 签发 / 过期时刻）+ 权限数
   + 有效期 —— 信息与原来那一行文字相同，只是排版成三枚 chip，好扫读。 */
function authInfoHtml(){
  const perms=AUTH_INFO.permissions||[];
  const kind=AUTH_INFO.kind||'token', prefix=AUTH_INFO.prefix||'';
  const token=kind+':'+(prefix?prefix+'/':'')+('*'.repeat(24));
  const cap=(AUTH_INFO.renew&&AUTH_INFO.renew.max_expires_at)||0;
  const tip='kind: '+(AUTH_INFO.kind||'-')
    +'\nprefix: '+(AUTH_INFO.prefix||'-')
    +'\n签发: '+fmtTs(AUTH_INFO.issued_at)
    +'\n单次过期: '+fmtTs(AUTH_INFO.expires_at)
    +(cap?'\n最长至: '+fmtTs(cap):'')
    +'\n（页面会自动续期，单次过期时刻随之前移）';
  const chips=['<span class="ai-chip ai-token" title="'+esc(tip)+'">'
               +esc(token)+'</span><br>',
               '<span class="ai-chip">'+perms.length+' 项权限</span>'];
  const exp=expChip(AUTH_INFO.expires_at,cap);
  if(exp) chips.push(exp);
  const rn=renewChip(AUTH_INFO.renew);
  if(rn) chips.push(rn);
  return chips.join('');
}

/* 有效期徽标：无过期时间 → 绿色「永不过期」；≤3 天转警示色。
   可续期时**看绝对上限**（``cap`` = renew.max_expires_at）：单次有效期会随
   自动续期不断前移，盯着它只会一直显示「快过期」。 */
function expChip(ts,cap){
  const byCap=!!cap&&(!ts||cap<ts);
  const end=byCap?cap:ts;
  if(!end) return '<span class="ai-chip ai-exp never">永不过期</span>';
  const days=Math.round((end*1000-Date.now())/86400000);
  const label=days>0?(byCap?`最长 ${days} 日后`:`${days} 日后过期`):'即将过期';
  return `<span class="ai-chip ai-exp${days<=3?' warn':''}">${label}</span>`;
}

/* ---------------- token 续期（短有效期 + 自动续期） ---------------- */
/* 网页 token 是短有效期（server.auth.token-ttl），打开页面即续一次、此后
   每 10 分钟续一次；服务端按签发时随 token 下发的续期策略决定是否延长、
   最长到 token-max-ttl。失败一律静默 —— 真过期时数据请求自然 401，由
   ensureAuth() 接管（不要在这里弹窗）。 */
const AUTH_RENEW_MS=10*60*1000;      // 定期续期间隔
const AUTH_WATCH_MS=15000;           // 授权状态看门狗间隔
let AUTH_LAST=null;                  // 最近一次已知授权态（null = 尚未探测）

/* 秒 → 人话（与服务端 _fmt_ttl 同口径） */
function fmtDur(s){
  s=Math.round(Number(s)||0);
  if(s>=86400) return (s/86400).toFixed(1).replace(/\.0$/,'')+' 天';
  if(s>=3600) return (s/3600).toFixed(1).replace(/\.0$/,'')+' 小时';
  if(s>=60) return Math.round(s/60)+' 分钟';
  return s+' 秒';
}

/* 续期徽标：可续 → 单次时长 + 绝对上限；不可续 → 不显示 */
function renewChip(rn){
  if(!rn||!rn.allowed) return '';
  const cap=rn.max_expires_at?('最长至 '+fmtTs(rn.max_expires_at)):'无绝对上限';
  return '<span class="ai-chip ai-renew">可续期 · 单次 '
    +esc(fmtDur(rn.max_duration))+' · '+esc(cap)+'</span>';
}

async function renewAuth(){
  try{
    const r=await fetch('/api/auth/renew',{method:'POST'});
    if(!r.ok) return false;
    AUTH_LAST=true;                       // 续期成功 → 状态就是「已授权」
    if(authPanelOpen()) loadAuthInfo();   // 面板开着 → 刷新过期时间
    return true;
  }catch(e){ return false; }
}

/* 面板里的手动续期：不可续期时按钮本来就禁用，这里仍兜一层错误提示 */
async function renewAuthManual(){
  const btn=$('auth-renew');
  if(btn) btn.disabled=true;
  setAuthMsg('正在续期…',false);
  const ok=await renewAuth();
  if(btn) btn.disabled=false;
  if(ok){ setAuthMsg('已续期，过期时间已更新',false); await loadAuthInfo(); }
  else setAuthMsg('续期被拒（未授予续期 / 已过期 / 已达上限）',true);
}

/* 授权态看门狗：定期（以及回到前台时）探一次 /api/auth/check，
   状态一旦翻转就自动处理，不必手动刷新页面：
     - 未授权 → 已授权（别的标签页 / 别的窗口刚申请）：整页刷新重取资源；
     - 已授权 → 失效（被撤销 / 过期）：清掉单飞状态，重新走申请流程。 */
async function watchAuthState(){
  if(document.hidden) return;              // 后台标签页不打扰
  const now=await authCheck();
  if(authPanelOpen()) loadAuthInfo();
  if(AUTH_LAST===null){ AUTH_LAST=now; return; }
  if(now===AUTH_LAST) return;
  AUTH_LAST=now;
  if(now){ location.reload(); }            // 权限到手 → 重取全部资源
  else{ _authPromise=null; ensureAuth(); } // 失效 → 重新申请（弹面板）
}

/* ---------------- 权限组可用性（覆盖判定） ---------------- */
/* 当前 token 是否**完整覆盖**该组的每一条权限：
     ✓ 全部覆盖 / ✗ 有缺口 / — 未授权（无 token）/ ? 判定不可用 */
let _covSeq=0;
function coverageState(g){
  if(!AUTH_INFO.authorized) return 'none';
  if(g._cover===true) return 'ok';
  if(g._cover===false) return 'no';
  return 'unknown';
}
const COV_TEXT={
  ok:['✓','当前 token 完整覆盖该组全部权限'],
  no:['✗','当前 token 未完整覆盖（有权限不可用，或与否定权限冲突）'],
  none:['—','尚未授权：无法判定'],
  unknown:['?','判定不可用（token 缺「授权管理」这类 @self 权限？）'],
};
function paintCoverage(gid){
  const el=document.querySelector('#auth-perms .cov[data-group="'+gid+'"]');
  if(!el) return;
  const g=AUTH_GROUPS.find(x=>x.id===gid)||{};
  const pair=COV_TEXT[coverageState(g)]||COV_TEXT.unknown;
  el.textContent=pair[0];
  el.className='cov '+coverageState(g);
  el.title=pair[1];
}
/* 逐组问服务端 covers/@self（用 fetch 而非 apiFetch：403 不该触发授权流程） */
async function checkAuthCoverage(){
  if(!authPanelOpen()) return;
  const seq=++_covSeq;
  if(!AUTH_INFO.authorized){          // 无 token → 全部灰横线
    AUTH_GROUPS.forEach(g=>{ g._cover=null; paintCoverage(g.id); });
    return;
  }
  await Promise.all(AUTH_GROUPS.map(async g=>{
    let st=null;
    try{
      const r=await fetch('/api/auth/covers?permissions='
        +encodeURIComponent((g.permission||[]).join(',')));
      if(r.ok){ const d=await r.json(); st=!!d.covered; }
      else console.warn('[reader] covers 判定失败：',g.id,r.status);
    }catch(e){ console.warn('[reader] covers 请求失败：',g.id,e); }
    if(seq!==_covSeq) return;         // 面板已重开 → 丢弃过期结果
    g._cover=st;
    paintCoverage(g.id);
  }));
}

/* 权限组：只给组名（细节放 title，悬停可见），不铺权限串 */
let AUTH_OPTIONS_ERR='';        // 菜单取不到时的原因（面板里要能看见，不静默）
function renderAuthPerms(){
  const box=$('auth-perms');
  if(!box) return;
  if(!AUTH_GROUPS.length&&AUTH_OPTIONS_ERR)
    setAuthMsg(AUTH_OPTIONS_ERR,true);
  box.innerHTML=AUTH_GROUPS.map(g=>{
    const req=g.type==='required';
    const checked=(req||g.type==='default')?' checked':'';
    const cls=req?' class="req"':'';
    const tip=(req?'必选\n':'')+(g.permission||[]).join('\n');
    return '<label'+cls+' title="'+esc(tip)+'">'+
      '<input type="checkbox" data-group="'+esc(g.id)+'"'+checked+
      (req?' disabled':'')+'><span><b>'+esc(g.label)+'</b></span>'+
      '<i class="cov" data-group="'+esc(g.id)+'"></i></label>';
  }).join('');
  AUTH_GROUPS.forEach(g=>paintCoverage(g.id));   // 重渲染后恢复标记
}

/* ---------------- 授权面板（右上按钮开合；401 流程会 await 它） ---------------- */
let _authWait=null;                     // {resolve, promise}

function authPanelOpen(){
  const p=$('auth-panel');
  return !!(p&&p.classList.contains('show'));
}

/* 核对码显示：点「申请授权」前只给等长掩码，点击后才亮出真码供人工比对。
   注意：这是**可选**展示件，缺节点时必须静默跳过 —— 绝不能让它的异常
   把 openAuthPanel 挡在 renderAuthPerms 之前（那会表现为「看不到权限组」）。 */
let AUTH_CODE_SHOWN=false;
function paintAuthCode(){
  const el=$('auth-code');
  if(!el) return;
  const n=Math.max(1,AUTH_CODE_LEN||6);
  el.textContent=AUTH_CODE_SHOWN?AUTH_CODE:'·'.repeat(n);
  el.classList.toggle('masked',!AUTH_CODE_SHOWN);
  // 长码在 344px 宽的面板里会顶破边界：<=10 位用最大号，<=24 位中号，
  // 更长走紧凑档（换行由 CSS 的 break-all 兜底，任何位数都不会溢出）。
  el.classList.toggle('mid',n>10&&n<=24);
  el.classList.toggle('compact',n>24);
}

function openAuthPanel(){
  const panel=$('auth-panel');
  if(!panel) return Promise.resolve(false);
  panel.classList.add('show');
  const ap=$('appear-panel');
  if(ap) ap.classList.remove('show');
  setAuthMsg('',false);
  const doBtn=$('auth-do');
  if(doBtn) doBtn.disabled=false;
  AUTH_CODE_SHOWN=false;
  AUTH_CODE=genAuthCode(AUTH_CODE_LEN||6);
  // 先渲染权限组（面板主体），核对码等展示件放后面且各自独立
  renderAuthPerms();
  paintAuthCode();
  loadAuthInfo();
  // 位数以服务端配置为准（幂等；首次打开时可能还没拉过菜单）
  loadAuthOptionsRetry(3).then(()=>{
    AUTH_CODE=AUTH_CODE_LEN>0?genAuthCode(AUTH_CODE_LEN):'';
    const row=$('auth-code-row');
    if(row) row.style.display=AUTH_CODE_LEN>0?'':'none';
    renderAuthPerms();
    paintAuthCode();
    checkAuthCoverage();             // 菜单到位后逐组判定可用性
  });
  if(_authWait) return _authWait.promise;
  let resolve;
  const promise=new Promise(r=>{ resolve=r; });
  _authWait={resolve,promise};
  return promise;
}

function closeAuthPanel(){
  $('auth-panel').classList.remove('show');
  settleAuth(false);
}

function settleAuth(v){
  const w=_authWait;
  _authWait=null;
  if(w) w.resolve(v);
}

function toggleAuthPanel(){
  if(authPanelOpen()) closeAuthPanel(); else openAuthPanel();
}

/* 申请授权：成功 → 强制刷新界面（换新 cookie 重取全部资源） */
async function applyAuth(){
  const ids=[...document.querySelectorAll('#auth-perms input[data-group]')]
    .filter(cb=>cb.checked).map(cb=>cb.dataset.group);
  if(!ids.length){ setAuthMsg('请至少勾选一项',true); return; }
  $('auth-do').disabled=true;
  AUTH_CODE_SHOWN=true;                    // 已提交：亮出核对码，供终端比对
  paintAuthCode();
  setAuthMsg(AUTH_CODE_LEN>0
    ?`请在控制台输入核对码（${AUTH_CODE_LEN} 位）…`:'请在控制台确认（y/N）…',false);
  const payload={groups:ids,client_id:CLIENT_ID};
  if(AUTH_CODE_LEN>0) payload.code=AUTH_CODE;
  try{
    const r=await fetch('/api/auth/request',{
      method:'POST',
      headers:{'Content-Type':'application/json'},
      body:JSON.stringify(payload)
    });
    if(r.ok){ settleAuth(true); location.reload(); return; }
    let msg='HTTP '+r.status;
    try{ const d=await r.json(); if(d&&d.error) msg=d.error; }catch(e){}
    setAuthMsg(msg,true);
    $('auth-do').disabled=false;
  }catch(e){
    setAuthMsg('请求失败：'+e.message,true);
    $('auth-do').disabled=false;
  }
}

/* 撤销授权（revoke @self）：成功后清 cookie → 同样强制刷新界面 */
async function revokeAuth(){
  if(!confirm('撤销当前授权？页面会刷新，需要重新申请。')) return;
  $('auth-revoke').disabled=true;
  setAuthMsg('正在撤销…',false);
  try{
    const r=await fetch('/api/auth/revoke',{method:'POST'});
    if(!r.ok){
      let msg='HTTP '+r.status;
      try{ const d=await r.json(); if(d&&d.error) msg=d.error; }catch(e){}
      setAuthMsg(msg,true);
      $('auth-revoke').disabled=false;
      return;
    }
    AUTH_LAST=false;                 // 主动撤销：别让看门狗再自动弹一次面板
    settleAuth(false);
    location.reload();
  }catch(e){
    setAuthMsg('撤销失败：'+e.message,true);
    const rv=$('auth-revoke');
    if(rv) rv.disabled=false;
  }
}

function setAuthMsg(text,isErr){
  const el=$('auth-msg');
  if(!el){
    if(text&&isErr) console.warn('授权提示:',text);
    return;
  }
  el.textContent=text;
  el.className=isErr?'error':'';
}

/* ---------------- 初始化 ---------------- */
$('btn-expand-all').addEventListener('click',expandAll);
$('btn-collapse-all').addEventListener('click',collapseAll);
$('search-input').addEventListener('keydown',e=>{
  if(e.key==='Enter'){ e.preventDefault(); doSearch(); }
  else if(e.key==='Escape'){ e.target.value=''; e.target.blur(); }
});
$('btn-export').addEventListener('click',openExportPanel);
$('btn-cancel').addEventListener('click',()=>$('mask').classList.remove('show'));
$('mask').addEventListener('click',e=>{if(e.target.id==='mask')$('mask').classList.remove('show');});
$('btn-do').addEventListener('click',doExport);

$('btn-auth').addEventListener('click',toggleAuthPanel);
$('auth-do').addEventListener('click',applyAuth);
$('auth-revoke').addEventListener('click',revokeAuth);
$('auth-renew').addEventListener('click',renewAuthManual);
document.addEventListener('click',e=>{
  if(!authPanelOpen()) return;
  if(e.target.closest('#auth-panel')||e.target.closest('#btn-auth')) return;
  closeAuthPanel();                 // 点面板外 = 关闭
});
document.addEventListener('keydown',e=>{
  if(e.key==='Escape'&&authPanelOpen()) closeAuthPanel();
});

buildAppearPanel();
initAppearEvents();

loadTree();
loadFormats();
ensureAuth();
loadAuthInfo();                     // 授权按钮的状态/高亮

renewAuth();                        // 打开页面先续一次 token
setInterval(renewAuth,AUTH_RENEW_MS);
setInterval(watchAuthState,AUTH_WATCH_MS);   // 状态翻转自动处理
document.addEventListener('visibilitychange',()=>{
  if(!document.hidden) watchAuthState();     // 回到前台先探一次
});

