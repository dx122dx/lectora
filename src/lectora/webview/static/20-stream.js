"use strict";
/* 流式列表：数据泵 + 订阅式渲染 + 目录计数懒求值。 */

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
  }
  // 每帧都回调：进度不只随「新渲染出的条目」变化，也会随 total / done 变化
  // （搜索的 total 是扫完才补发的尾行，那一帧没有新条目可渲染）
  if(f.onProgress) f.onProgress(st);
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
