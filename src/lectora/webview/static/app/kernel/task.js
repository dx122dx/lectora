// SPDX-License-Identifier: AGPL-3.0-only
// SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
/* 任务轮询工具：placeholder 延迟加载与导出任务共用节拍与取消信号。 */

import { abortError } from 'app/kernel/view.js';

export const TASK_POLL_MS=400;

export function sleep(ms, signal){
  return new Promise((resolve,reject)=>{
    if(signal&&signal.aborted){ reject(abortError()); return; }
    let timer=0;
    const onAbort=()=>{
      clearTimeout(timer);
      reject(abortError());
    };
    if(signal) signal.addEventListener('abort', onAbort, {once:true});
    timer=setTimeout(()=>{
      if(signal) signal.removeEventListener('abort', onAbort);
      resolve();
    }, ms);
  });
}

export async function pollTask(read, { intervalMs=TASK_POLL_MS, signal, onState } = {}){
  for(;;){
    if(signal&&signal.aborted) throw abortError();
    const st=await read(signal);
    if(onState) onState(st);
    if(st.state!=='running') return st;
    await sleep(intervalMs, signal);
  }
}
