// SPDX-License-Identifier: AGPL-3.0-only
// SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
/* 页面注册表与 hash 路由：激活时创建 AbortController，离开时卸载并中止。 */

import { isAbortError } from 'app/kernel/view.js';

export function createRouter({ pages, ctx, windowRef }){
  const win=windowRef||window;
  const byId=new Map(pages.map(p=>[p.id,p]));
  let currentId=null;
  let currentPage=null;
  let controller=null;

  function idFromHash(){
    const m=/^#\/([a-z0-9-]+)/i.exec(win.location.hash||'');
    return m&&byId.has(m[1])?m[1]:null;
  }

  async function activate(id, params={}){
    const page=byId.get(id);
    if(!page) return false;
    if(currentPage){
      try{ currentPage.unmount(); }catch(e){}
      if(controller) controller.abort();
      currentPage=null; controller=null;
    }
    currentId=id;
    controller=new AbortController();
    currentPage=page;
    try{
      await page.mount(ctx, params, controller.signal);
    }catch(e){
      if(!isAbortError(e)) console.error('[reader] 页面挂载失败：',id,e);
    }
    return true;
  }

  function onHashChange(){
    const id=idFromHash();
    if(id && id!==currentId) activate(id);
  }

  function start(initialId, initialParams={}){
    win.addEventListener('hashchange', onHashChange);
    return activate(idFromHash()||initialId, initialParams);
  }

  function go(id, params={}){
    const hash='#/'+id;
    if((win.location.hash||'')!==hash) win.location.hash=hash;
    return activate(id, params);
  }

  return { start, go, current:()=>currentId };
}
