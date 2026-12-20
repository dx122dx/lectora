// SPDX-License-Identifier: AGPL-3.0-only
// SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
/* NDJSON 逐行读取（纯解析，不含业务）。 */

import { abortError } from 'app/kernel/view.js';

export async function readNdjson(response, cb, { signal } = {}){
  const r=response;
  if(!r.body||!r.body.getReader)
    throw new Error('浏览器不支持流式读取，请强刷页面');
  const reader=r.body.getReader(), dec=new TextDecoder('utf-8');
  let buf='';
  for(;;){
    if(signal&&signal.aborted){
      try{ await reader.cancel(); }catch(e){}
      throw abortError();
    }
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
