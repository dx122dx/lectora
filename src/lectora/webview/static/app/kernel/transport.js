// SPDX-License-Identifier: AGPL-3.0-only
// SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
/* 唯一 HTTP 出口：401 触发授权并单飞重试、豁免端点、错误归一、JSON 与流两种形态。 */

import { readNdjson } from 'app/kernel/stream.js';

export function createTransport({ authorize, fetchImpl }){
  const doFetch=fetchImpl||((url,opts)=>fetch(url,opts));

  async function request(path, { method='GET', body, headers, signal, authRetry=true } = {}){
    const init={ method, signal };
    if(headers) init.headers=headers;
    if(body!==undefined)
      init.body=(typeof body==='string')?body:JSON.stringify(body);
    let r=await doFetch(path, init);
    if(r.status===401&&authRetry){
      const ok=await authorize();
      if(!ok) throw new Error('未授权：请先在授权面板申请');
      r=await doFetch(path, init);
    }
    return r;
  }

  async function errorFrom(r){
    let msg='HTTP '+r.status;
    try{ const d=await r.json(); if(d&&d.error) msg=d.error; }catch(e){}
    return new Error(msg);
  }

  async function jsonOf(r){
    if(!r.ok) throw await errorFrom(r);
    return r.json();
  }

  function get(path, { signal, authRetry=true } = {}){
    return request(path, { signal, authRetry });
  }

  function post(path, body, { signal, authRetry=true, headers } = {}){
    return request(path, {
      method:'POST', body, signal, authRetry,
      headers:Object.assign({'Content-Type':'application/json'}, headers||{}),
    });
  }

  async function getJson(path, opts){
    return jsonOf(await get(path, opts));
  }

  async function postJson(path, body, opts){
    return jsonOf(await post(path, body, opts));
  }

  async function openRows(path, cb, { signal, authRetry=true } = {}){
    const r=await get(path, { signal, authRetry });
    if(!r.ok) throw await errorFrom(r);
    await readNdjson(r, cb, { signal });
  }

  return { get, post, getJson, postJson, openRows };
}
