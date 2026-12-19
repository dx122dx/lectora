/* 勾选集合与已选数量（含异步目录计数）。 */

import { $ } from 'app/kernel/dom.js';

export function createSelection({ transport }){
  const items=new Map();
  let selSeq=0;

  function has(path){ return items.has(path); }
  function set(path,meta){ items.set(path,meta); }
  function remove(path){ items.delete(path); }
  function entries(){ return [...items.values()]; }
  function size(){ return items.size; }

  function paintCount(n){
    $('sel-num').textContent=String(n);
    $('exp-n').textContent=String(n);
    $('btn-export').textContent=n>0?`导出 (${n} 篇)`:'导出';
  }

  /* 计数口径：共 N 篇（md 记 1；dir 由服务端递归统计后异步求和） */
  async function updateCount(){
    const seq=++selSeq;
    const list=[...items.values()];
    const dirs=list.filter(x=>x.kind==='dir').map(x=>x.path);
    let n=list.length-dirs.length;
    paintCount(n);
    if(!dirs.length) return;
    try{
      const data=await transport.getJson('/api/count?'
        +dirs.map(p=>'paths='+encodeURIComponent(p)).join('&'));
      if(seq!==selSeq) return;
      for(const p of dirs) n+=(data.counts&&data.counts[p])||0;
      paintCount(n);
    }catch(e){ /* 计数失败时保留即时值 */ }
  }

  return { has, set, remove, entries, size, updateCount, paintCount };
}
