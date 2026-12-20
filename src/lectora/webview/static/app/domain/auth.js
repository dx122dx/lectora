// SPDX-License-Identifier: AGPL-3.0-only
// SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
/* 授权状态、申请/续期/撤销、摘要、覆盖判定与状态看门狗（不含面板 DOM）。 */

export const AUTH_RENEW_MS=10*60*1000;      // 定期续期间隔
export const AUTH_WATCH_MS=15000;           // 授权状态看门狗间隔

const AUTH_CODE_MAX=64;                     // 与服务端 ASKING_CODE_MAX_LEN 一致

/* 客户端标识：仅作服务端「同一客户端只问一次」的询问分组键（非授权因子）。 */
const CLIENT_ID=(function(){
  try{
    const a=new Uint8Array(8);
    if(window.crypto&&crypto.getRandomValues) crypto.getRandomValues(a);
    else for(let i=0;i<a.length;i++) a[i]=Math.floor(Math.random()*256);
    return [...a].map(b=>b.toString(16).padStart(2,'0')).join('');
  }catch(e){ return 'c'+Math.random().toString(16).slice(2); }
})();

/* 位数上限：服务端给的值一律先夹紧再用 —— 直接 `new Uint8Array(n)` 会被
   离谱的值打成 RangeError，表现为「面板打开了但权限组空白」。 */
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

export function createAuth({ transport, isPanelOpen=()=>false, promptAuthorization }){
  let groups=[];
  let optionsError='';
  let codeLen=6;
  let info={authorized:false};
  let last=null;                         // 最近一次已知授权态（null = 尚未探测）
  let authPromise=null;
  let covSeq=0;
  const subs=new Set();

  function emit(kind){
    for(const fn of [...subs]){ try{ fn(kind); }catch(e){} }
  }

  async function check(){
    try{
      const r=await transport.get('/api/auth/check',{authRetry:false});
      if(!r.ok) return false;
      const d=await r.json();
      return !!d.authed;
    }catch(e){ return false; }
  }

  async function loadOptions(){
    try{
      const r=await transport.get('/api/auth/permissions',{authRetry:false});
      if(!r.ok){
        optionsError=`权限组菜单不可用（HTTP ${r.status}）——请确认服务端已启动`;
        console.warn('loadAuthOptions:',optionsError);
        emit('options');
        return;
      }
      const d=await r.json();
      if(Array.isArray(d.groups)) groups=d.groups;
      const ac=d.asking_code||{};
      if(typeof ac.length==='number'&&isFinite(ac.length)){
        const n=Math.trunc(ac.length);
        if(n>=0&&n<=AUTH_CODE_MAX) codeLen=n;
        else{
          codeLen=0;                 // 不合理 → 按「不使用核对码」处理
          console.warn('[reader] 服务端核对码位数不合理，已按不使用处理：',ac.length);
        }
      }
      optionsError=groups.length
        ?'':'服务端未配置权限组（config.json → server.auth.groups）';
    }catch(e){
      optionsError='权限组菜单请求失败：'+(e&&e.message?e.message:e);
      console.warn('loadAuthOptions:',optionsError);
    }
    emit('options');
  }

  /* 面板打开时拉菜单：服务端刚重启 / 网络抖动都只表现为列表为空，
     这里自动重试几次，成功后由调用方重渲染（失败时原因会显示在面板里）。 */
  async function loadOptionsRetry(tries){
    await loadOptions();
    if(groups.length||tries<=1) return;
    await new Promise(r=>setTimeout(r,500));
    await loadOptionsRetry(tries-1);
  }

  /* 单飞：首屏 tree / formats / chapter 会并发 401，只申请一次。 */
  function ensureAuth(){
    if(!authPromise) authPromise=ensureOnce();
    return authPromise;
  }

  async function ensureOnce(){
    try{
      if(await check()) return true;
      await loadOptions();
      return await promptAuthorization();
    }finally{
      authPromise=null;
    }
  }

  async function loadInfo(){
    try{
      const r=await transport.get('/api/auth/info',{authRetry:false});
      info=r.ok?await r.json():{authorized:false};
    }catch(e){ info={authorized:false}; }
    emit('info');
    return info;
  }

  async function renew(){
    try{
      const r=await transport.post('/api/auth/renew', undefined, {authRetry:false});
      if(!r.ok) return false;
      last=true;                       // 续期成功 → 状态就是「已授权」
      if(isPanelOpen()) await loadInfo();
      return true;
    }catch(e){ return false; }
  }

  /* 授权态看门狗：定期以及回到前台时探一次 /api/auth/check，
     状态翻转自动处理：未授权 → 已授权整页刷新重取；已授权 → 失效则重新申请。 */
  async function watch(){
    if(document.hidden) return;              // 后台标签页不打扰
    const now=await check();
    if(isPanelOpen()) await loadInfo();
    if(last===null){ last=now; return; }
    if(now===last) return;
    last=now;
    if(now){ location.reload(); }            // 权限到手 → 重取全部资源
    else{ authPromise=null; ensureAuth(); }  // 失效 → 重新申请（弹面板）
  }

  /* 逐组问服务端 covers/@self（authRetry:false：403 不该触发授权流程） */
  async function refreshCoverage(){
    if(!isPanelOpen()) return;
    const seq=++covSeq;
    if(!info.authorized){
      groups.forEach(g=>{ g._cover=null; });
      emit('coverage');
      return;
    }
    await Promise.all(groups.map(async g=>{
      let st=null;
      try{
        const r=await transport.get('/api/auth/covers?permissions='
          +encodeURIComponent((g.permission||[]).join(',')),{authRetry:false});
        if(r.ok){ const d=await r.json(); st=!!d.covered; }
        else console.warn('[reader] covers 判定失败：',g.id,r.status);
      }catch(e){ console.warn('[reader] covers 请求失败：',g.id,e); }
      if(seq!==covSeq) return;         // 面板已重开 → 丢弃过期结果
      g._cover=st;
      emit('coverage');
    }));
  }

  async function requestAuth({ groupIds, code }){
    const payload={groups:groupIds,client_id:CLIENT_ID};
    if(codeLen>0) payload.code=code;
    try{
      const r=await transport.post('/api/auth/request', payload, {authRetry:false});
      if(r.ok) return {ok:true};
      let msg='HTTP '+r.status;
      try{ const d=await r.json(); if(d&&d.error) msg=d.error; }catch(e){}
      return {ok:false, error:msg};
    }catch(e){
      return {ok:false, error:'请求失败：'+e.message};
    }
  }

  async function revoke(){
    try{
      const r=await transport.post('/api/auth/revoke', undefined, {authRetry:false});
      if(!r.ok){
        let msg='HTTP '+r.status;
        try{ const d=await r.json(); if(d&&d.error) msg=d.error; }catch(e){}
        return {ok:false, error:msg};
      }
      last=false;                      // 主动撤销：别让看门狗再自动弹一次面板
      return {ok:true};
    }catch(e){
      return {ok:false, error:'撤销失败：'+e.message};
    }
  }

  return {
    subscribe(fn){ subs.add(fn); return ()=>{ subs.delete(fn); }; },
    check, loadOptions, loadOptionsRetry, ensureAuth, loadInfo, renew,
    watch, refreshCoverage, requestAuth, revoke,
    genCode(n){ return genAuthCode(n===undefined?codeLen:n); },
    get groups(){ return groups; },
    get optionsError(){ return optionsError; },
    get codeLen(){ return codeLen; },
    get info(){ return info; },
  };
}
