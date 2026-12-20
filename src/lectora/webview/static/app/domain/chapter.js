// SPDX-License-Identifier: AGPL-3.0-only
// SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
/* 阅读区：章节、目录页与搜索的取数、延迟加载进度与渲染。 */

import { $, esc } from 'app/kernel/dom.js';
import { isAbortError } from 'app/kernel/view.js';
import { sleep } from 'app/kernel/task.js';
import { tagBadges } from 'app/domain/tags.js';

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

export function createChapter({ transport, dataStream, counts, tree, closeSideIfNarrow }){
  let seq=0;
  let signal=null;

  function bind(nextSignal){ signal=nextSignal; }
  function invalidate(){ seq++; }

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

  /* 服务端返回 loading（占位符加载未完成）时：等它跑完再取一次。 */
  async function waitLoadDone(path,currentSeq){
    for(;;){
      if(currentSeq!==seq) return;
      try{
        const s=await transport.getJson(
          '/api/task?kind=placeholder&key='+encodeURIComponent(path),{signal});
        if(s.state!=='running') return;
        let msg=s.message||s.phase||'处理中…';
        let prog=s.total>0?`  ${s.done}/${s.total}`:'';
        ensureLoadingBar(`正在加载：${msg}${prog}`);
      }catch(e){ return; }
      try{ await sleep(400, signal); }catch(e){ return; }
    }
  }

  async function openChapter(path){
    const currentSeq=++seq;
    const rd=$('reader');
    ensureLoadingBar('正在加载章节…');
    rd.classList.remove('loading-error');
    rd.classList.add('loading');

    // 轮询进度：请求返回前一直刷
    let stopPoll=false;
    (async()=>{
      while(!stopPoll && currentSeq===seq && !(signal&&signal.aborted)){
        try{
          const s=await transport.getJson(
            '/api/task?kind=placeholder&key='+encodeURIComponent(path),{signal});
          if(stopPoll || currentSeq!==seq) return;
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
        }catch(e){ if(isAbortError(e)) return; }
        try{ await sleep(400, signal); }catch(e){ return; }
      }
    })();

    try{
      const r=await transport.get('/api/chapter?path='+encodeURIComponent(path),{signal});
      stopPoll=true;
      if(currentSeq!==seq) return;
      if(!r.ok){
        rd.classList.remove('loading');
        rd.innerHTML=`<div class="empty">章节加载失败（${r.status}）</div>`;
        return;
      }
      let c=await r.json();
      if(currentSeq!==seq) return;

      // 服务端未阻塞：占位符还在加载 → 等完成后重取一次（首屏不再卡住）
      while(c.state==='loading'){
        await waitLoadDone(path,currentSeq);
        if(currentSeq!==seq) return;
        const rr=await transport.get('/api/chapter?path='+encodeURIComponent(path),{signal});
        c=await rr.json();
        if(currentSeq!==seq) return;
      }

      // 查最终状态：延迟加载失败时显示横幅
      let loadError=null;
      try{
        const s=await transport.getJson(
          '/api/task?kind=placeholder&key='+encodeURIComponent(path),{signal});
        if(s.state==='error') loadError=s.error||s.message||'加载失败';
      }catch(e){ if(isAbortError(e)) return; }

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
      if(closeSideIfNarrow) closeSideIfNarrow();
      tree.revealInTree(path,signal);      // 左右联动：左侧定位并高亮
    }catch(err){
      stopPoll=true;
      if(isAbortError(err)) return;
      if(currentSeq===seq){
        rd.classList.remove('loading');
        rd.innerHTML=`<div class="empty">加载失败：${esc(err.message||err)}</div>`;
      }
    }
  }

  async function openDir(path){
    const currentSeq=++seq;
    const rd=$('reader');
    ensureLoadingBar('正在加载目录…');
    rd.classList.remove('loading-error');
    rd.classList.add('loading');
    try{
      const r=await transport.get('/api/chapter?path='+encodeURIComponent(path),{signal});
      if(currentSeq!==seq) return;
      if(!r.ok){
        const d=await r.json().catch(()=>({}));
        rd.classList.remove('loading');
        rd.innerHTML=`<div class="empty">${esc(d.error||'目录加载失败')}</div>`;
        return;
      }
      let c=await r.json();
      if(currentSeq!==seq) return;
      while(c.state==='loading'){                     // 占位符目录：等它跑完
        await waitLoadDone(path,currentSeq);
        if(currentSeq!==seq) return;
        const rr=await transport.get('/api/chapter?path='+encodeURIComponent(path),{signal});
        c=await rr.json();
        if(currentSeq!==seq) return;
      }
      renderDirPage(path,c);
    }catch(err){
      if(isAbortError(err)) return;
      if(currentSeq===seq){
        rd.classList.remove('loading');
        rd.innerHTML=`<div class="empty">加载失败：${esc(err.message||err)}</div>`;
      }
    }
  }

  /* 目录页正文（标题 / 描述 / 面包屑 / 卷正文）与子条目流互不阻塞 */
  function renderDirPage(path,c){
    const rd=$('reader');
    rd.classList.remove('loading');
    const key=dataStream.nodeFeedKey(path);
    const st=dataStream.ensureNodeStream(key,off=>dataStream.nodeUrl(path,off));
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
    dataStream.makeFeed({
      key,
      box:()=>items,
      root:()=>$('main'),
      row:dirItemRow,
      onBatch:scope=>{ counts.watchMain(scope); },
      onProgress:paintTotal,
    });
    paintTotal(st);
    $('main').scrollTop=0;
    if(closeSideIfNarrow) closeSideIfNarrow();
    tree.revealInTree(path,signal);
  }

  /* ---------------- 搜索（同一条流：结果逐条浮现 + 哨兵续载） ---------------- */
  async function doSearch(){
    const q=$('search-input').value.trim();
    if(!q) return;
    const currentSeq=++seq;
    const rd=$('reader');
    ensureLoadingBar('正在搜索…');
    rd.classList.remove('loading-error');
    rd.classList.add('loading');
    const st=dataStream.ensureNodeStream('search:'+q,off=>
      '/api/search?q='+encodeURIComponent(q)+'&offset='+off);
    await waitStreamHead(st);
    if(currentSeq!==seq) return;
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
      const off=dataStream.onStreamUpdate(st,s=>{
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
    // total 是扫完才补发的尾行：扫的过程中先报已收到的条数
    const paint=s=>{
      if(typeof s.total==='number'&&s.total>0) totalEl.textContent=`共 ${s.total} 条结果`;
      else if(s.done) totalEl.textContent='无匹配结果';
      else totalEl.textContent=`搜索中… 已 ${s.items.length} 条`;
    };
    dataStream.makeFeed({key,box:()=>items,root:()=>$('main'),row:searchItemRow,onProgress:paint});
    paint(dataStream.ensureNodeStream(key));
    $('main').scrollTop=0;
  }

  return { bind, invalidate, openChapter, openDir, renderDirPage, doSearch };
}
