// SPDX-License-Identifier: AGPL-3.0-only
// SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
/* 目录计数：进入视口才求值 + 批量合并 + 节点级缓存。 */

import { $ } from 'app/kernel/dom.js';

export function createCounts({ transport }){
  const COUNT_SEEN=new Set();     // 已请求过的 path（失败会撤回以便重试）
  const COUNT_PENDING=new Set();  // 待批量请求
  const COUNT_EL=new Map();       // path → Set<元素>
  let countTimer=0;
  let watchTreeCounts=null, watchMainCounts=null;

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
      const data=await transport.getJson('/api/count?'
        +paths.map(p=>'paths='+encodeURIComponent(p)).join('&'));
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

  function watchTree(scope){
    if(!watchTreeCounts) watchTreeCounts=makeCountWatcher('tree');
    watchTreeCounts(scope);
  }

  function watchMain(scope){
    if(!watchMainCounts) watchMainCounts=makeCountWatcher('main');
    watchMainCounts(scope);
  }

  return { watchTree, watchMain };
}
