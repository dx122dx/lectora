// SPDX-License-Identifier: AGPL-3.0-only
// SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
/* 任务产物下载：按 kind/key/文件名取流式 Blob 并触发浏览器保存。 */

export async function downloadTaskFile(transport, kind, key, name){
  try{
    const path='/tasks/'+encodeURIComponent(kind)+'/'
      +encodeURIComponent(key)+'/'+encodeURIComponent(name);
    const r=await transport.get(path);
    if(!r.ok) throw new Error('HTTP '+r.status);
    const blob=await r.blob();
    const url=URL.createObjectURL(blob);
    const a=document.createElement('a');
    a.href=url;
    a.download=name;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(()=>URL.revokeObjectURL(url),4000);
    return true;
  }catch(err){
    alert('下载失败：'+(err&&err.message?err.message:err));
    return false;
  }
}
