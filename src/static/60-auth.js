"use strict";
/* 授权：申请、续期、覆盖判定与授权面板。 */

/* ---------------- 授权（首次访问） ---------------- */


async function authCheck(){
  try{
    const r=await fetch('/api/auth/check');
    if(!r.ok) return false;
    const d=await r.json();
    return !!d.authed;
  }catch(e){ return false; }
}

/* 权限组菜单：后端（config.json 的 server.auth.groups）是唯一真相；
   拿不到就是空面板（提交会被后端按未知组名拒绝），前端不做兜底定义。 */
let AUTH_GROUPS=[];

/* 客户端标识：仅作服务端「同一客户端只问一次」的询问分组键（非授权因子）。 */
const CLIENT_ID=(function(){
  try{
    const a=new Uint8Array(8);
    if(window.crypto&&crypto.getRandomValues) crypto.getRandomValues(a);
    else for(let i=0;i<a.length;i++) a[i]=Math.floor(Math.random()*256);
    return [...a].map(b=>b.toString(16).padStart(2,'0')).join('');
  }catch(e){ return 'c'+Math.random().toString(16).slice(2); }
})();

/* 人工核对码：位数由服务端 config 的 server.auth.asking-code.length 决定
   （0 = 不使用核对码）。浏览器窗口**始终**显示；打开面板时生成、同一面板内
   重试沿用（重新打开重新生成）。 */
let AUTH_CODE='';
let AUTH_CODE_LEN=6;
/* 位数上限（与服务端 ASKING_CODE_MAX_LEN 一致）：服务端给的值一律先夹紧
   再用 —— 直接 `new Uint8Array(n)` 会被离谱的值打成 RangeError，
   表现为「面板打开了但权限组空白」（真实踩过：length=1145141919810）。 */
const AUTH_CODE_MAX=64;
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

async function loadAuthOptions(){
  try{
    const r=await fetch('/api/auth/permissions');
    if(!r.ok){
      AUTH_OPTIONS_ERR=`权限组菜单不可用（HTTP ${r.status}）——请确认服务端已启动`;
      console.warn('loadAuthOptions:',AUTH_OPTIONS_ERR);
      return;
    }
    const d=await r.json();
    if(Array.isArray(d.groups)) AUTH_GROUPS=d.groups;
    const ac=d.asking_code||{};
    if(typeof ac.length==='number'&&isFinite(ac.length)){
      const n=Math.trunc(ac.length);
      if(n>=0&&n<=AUTH_CODE_MAX) AUTH_CODE_LEN=n;
      else{
        AUTH_CODE_LEN=0;                 // 不合理 → 按「不使用核对码」处理
        console.warn('[reader] 服务端核对码位数不合理，已按不使用处理：',ac.length);
      }
    }
    AUTH_OPTIONS_ERR=AUTH_GROUPS.length
      ?'':'服务端未配置权限组（config.json → server.auth.groups）';
  }catch(e){
    AUTH_OPTIONS_ERR='权限组菜单请求失败：'+(e&&e.message?e.message:e);
    console.warn('loadAuthOptions:',AUTH_OPTIONS_ERR);
  }
}

/* 面板打开时拉菜单：服务端刚重启 / 网络抖动都只表现为列表为空，
   这里自动重试几次，成功后由调用方重渲染（失败时原因会显示在面板里）。 */
async function loadAuthOptionsRetry(tries){
  await loadAuthOptions();
  if(AUTH_GROUPS.length||tries<=1) return;
  await new Promise(r=>setTimeout(r,500));
  await loadAuthOptionsRetry(tries-1);
}

/* 单飞：首屏 tree / formats / chapter 会并发 401，只申请一次。 */
let _authPromise=null;
function ensureAuth(){
  if(!_authPromise) _authPromise=_ensureAuthOnce();
  return _authPromise;
}

async function _ensureAuthOnce(){
  try{
    if(await authCheck()) return true;
    await loadAuthOptions();
    return await openAuthPanel();     // 申请成功会刷新页面；关闭面板 = 放弃
  }finally{
    _authPromise=null;
  }
}

/* 当前授权摘要（query @self）：面板据此显示状态、决定撤销按钮是否可用 */
let AUTH_INFO={authorized:false};
async function loadAuthInfo(){
  try{
    const r=await fetch('/api/auth/info');
    AUTH_INFO=r.ok?await r.json():{authorized:false};
  }catch(e){ AUTH_INFO={authorized:false}; }
  renderAuthState();
  return AUTH_INFO;
}

/* 面板内的展示件一律容缺：任何单个节点缺失都不许影响其它节点（否则会
   表现为「面板打开了但内容空白」）。 */
function renderAuthState(){
  const ok=!!AUTH_INFO.authorized;
  const st=$('auth-state');
  if(st){
    st.textContent=ok?'已授权':'未授权';
    st.className=ok?'ok':'off';        // 徽标：绿 = 已授权 / 主题色 = 未授权
  }
  const btn=$('btn-auth');
  if(btn) btn.classList.toggle('need',!ok);
  const rv=$('auth-revoke');
  if(rv) rv.disabled=!ok;
  // 「立即续期」只在**当前 token 可续期**时可用（不可续时给出按钮标题说明）
  const rn=$('auth-renew');
  if(rn){
    const canRenew=ok&&!!(AUTH_INFO.renew&&AUTH_INFO.renew.allowed);
    rn.disabled=!canRenew;
    rn.title=canRenew?'':'当前授权不可续期（未授予续期 / 已过期 / 已达上限）';
  }
  const info=$('auth-info');
  if(info) info.innerHTML=ok?authInfoHtml():'尚未授权';
  checkAuthCoverage();               // 面板开着才跑（内部自查）
}

function fmtTs(ts){
  if(!ts) return '-';
  const d=new Date(ts*1000);
  if(isNaN(d.getTime())) return '-';
  const p=n=>String(n).padStart(2,'0');
  return `${d.getFullYear()}-${p(d.getMonth()+1)}-${p(d.getDate())} `
    +`${p(d.getHours())}:${p(d.getMinutes())}`;
}

/* 授权摘要（徽标行）：token 身份（悬停看 kind / 签发 / 过期时刻）+ 权限数
   + 有效期 —— 信息与原来那一行文字相同，只是排版成三枚 chip，好扫读。 */
function authInfoHtml(){
  const perms=AUTH_INFO.permissions||[];
  const kind=AUTH_INFO.kind||'token', prefix=AUTH_INFO.prefix||'';
  const token=kind+':'+(prefix?prefix+'/':'')+('*'.repeat(24));
  const cap=(AUTH_INFO.renew&&AUTH_INFO.renew.max_expires_at)||0;
  const tip='kind: '+(AUTH_INFO.kind||'-')
    +'\nprefix: '+(AUTH_INFO.prefix||'-')
    +'\n签发: '+fmtTs(AUTH_INFO.issued_at)
    +'\n单次过期: '+fmtTs(AUTH_INFO.expires_at)
    +(cap?'\n最长至: '+fmtTs(cap):'')
    +'\n（页面会自动续期，单次过期时刻随之前移）';
  const chips=['<span class="ai-chip ai-token" title="'+esc(tip)+'">'
               +esc(token)+'</span><br>',
               '<span class="ai-chip">'+perms.length+' 项权限</span>'];
  const exp=expChip(AUTH_INFO.expires_at,cap);
  if(exp) chips.push(exp);
  const rn=renewChip(AUTH_INFO.renew);
  if(rn) chips.push(rn);
  return chips.join('');
}

/* 有效期徽标：无过期时间 → 绿色「永不过期」；≤3 天转警示色。
   可续期时**看绝对上限**（``cap`` = renew.max_expires_at）：单次有效期会随
   自动续期不断前移，盯着它只会一直显示「快过期」。 */
function expChip(ts,cap){
  const byCap=!!cap&&(!ts||cap<ts);
  const end=byCap?cap:ts;
  if(!end) return '<span class="ai-chip ai-exp never">永不过期</span>';
  const days=Math.round((end*1000-Date.now())/86400000);
  const label=days>0?(byCap?`最长 ${days} 日后`:`${days} 日后过期`):'即将过期';
  return `<span class="ai-chip ai-exp${days<=3?' warn':''}">${label}</span>`;
}

/* ---------------- token 续期（短有效期 + 自动续期） ---------------- */
/* 网页 token 是短有效期（server.auth.token-ttl），打开页面即续一次、此后
   每 10 分钟续一次；服务端按签发时随 token 下发的续期策略决定是否延长、
   最长到 token-max-ttl。失败一律静默 —— 真过期时数据请求自然 401，由
   ensureAuth() 接管（不要在这里弹窗）。 */
const AUTH_RENEW_MS=10*60*1000;      // 定期续期间隔
const AUTH_WATCH_MS=15000;           // 授权状态看门狗间隔
let AUTH_LAST=null;                  // 最近一次已知授权态（null = 尚未探测）

/* 秒 → 人话（与服务端 _fmt_ttl 同口径） */
function fmtDur(s){
  s=Math.round(Number(s)||0);
  if(s>=86400) return (s/86400).toFixed(1).replace(/\.0$/,'')+' 天';
  if(s>=3600) return (s/3600).toFixed(1).replace(/\.0$/,'')+' 小时';
  if(s>=60) return Math.round(s/60)+' 分钟';
  return s+' 秒';
}

/* 续期徽标：可续 → 单次时长 + 绝对上限；不可续 → 不显示 */
function renewChip(rn){
  if(!rn||!rn.allowed) return '';
  const cap=rn.max_expires_at?('最长至 '+fmtTs(rn.max_expires_at)):'无绝对上限';
  return '<span class="ai-chip ai-renew">可续期 · 单次 '
    +esc(fmtDur(rn.max_duration))+' · '+esc(cap)+'</span>';
}

async function renewAuth(){
  try{
    const r=await fetch('/api/auth/renew',{method:'POST'});
    if(!r.ok) return false;
    AUTH_LAST=true;                       // 续期成功 → 状态就是「已授权」
    if(authPanelOpen()) loadAuthInfo();   // 面板开着 → 刷新过期时间
    return true;
  }catch(e){ return false; }
}

/* 面板里的手动续期：不可续期时按钮本来就禁用，这里仍兜一层错误提示 */
async function renewAuthManual(){
  const btn=$('auth-renew');
  if(btn) btn.disabled=true;
  setAuthMsg('正在续期…',false);
  const ok=await renewAuth();
  if(btn) btn.disabled=false;
  if(ok){ setAuthMsg('已续期，过期时间已更新',false); await loadAuthInfo(); }
  else setAuthMsg('续期被拒（未授予续期 / 已过期 / 已达上限）',true);
}

/* 授权态看门狗：定期（以及回到前台时）探一次 /api/auth/check，
   状态一旦翻转就自动处理，不必手动刷新页面：
     - 未授权 → 已授权（别的标签页 / 别的窗口刚申请）：整页刷新重取资源；
     - 已授权 → 失效（被撤销 / 过期）：清掉单飞状态，重新走申请流程。 */
async function watchAuthState(){
  if(document.hidden) return;              // 后台标签页不打扰
  const now=await authCheck();
  if(authPanelOpen()) loadAuthInfo();
  if(AUTH_LAST===null){ AUTH_LAST=now; return; }
  if(now===AUTH_LAST) return;
  AUTH_LAST=now;
  if(now){ location.reload(); }            // 权限到手 → 重取全部资源
  else{ _authPromise=null; ensureAuth(); } // 失效 → 重新申请（弹面板）
}

/* ---------------- 权限组可用性（覆盖判定） ---------------- */
/* 当前 token 是否**完整覆盖**该组的每一条权限：
     ✓ 全部覆盖 / ✗ 有缺口 / — 未授权（无 token）/ ? 判定不可用 */
let _covSeq=0;
function coverageState(g){
  if(!AUTH_INFO.authorized) return 'none';
  if(g._cover===true) return 'ok';
  if(g._cover===false) return 'no';
  return 'unknown';
}
const COV_TEXT={
  ok:['✓','当前 token 完整覆盖该组全部权限'],
  no:['✗','当前 token 未完整覆盖（有权限不可用，或与否定权限冲突）'],
  none:['—','尚未授权：无法判定'],
  unknown:['?','判定不可用（token 缺「授权管理」这类 @self 权限？）'],
};
function paintCoverage(gid){
  const el=document.querySelector('#auth-perms .cov[data-group="'+gid+'"]');
  if(!el) return;
  const g=AUTH_GROUPS.find(x=>x.id===gid)||{};
  const pair=COV_TEXT[coverageState(g)]||COV_TEXT.unknown;
  el.textContent=pair[0];
  el.className='cov '+coverageState(g);
  el.title=pair[1];
}
/* 逐组问服务端 covers/@self（用 fetch 而非 apiFetch：403 不该触发授权流程） */
async function checkAuthCoverage(){
  if(!authPanelOpen()) return;
  const seq=++_covSeq;
  if(!AUTH_INFO.authorized){          // 无 token → 全部灰横线
    AUTH_GROUPS.forEach(g=>{ g._cover=null; paintCoverage(g.id); });
    return;
  }
  await Promise.all(AUTH_GROUPS.map(async g=>{
    let st=null;
    try{
      const r=await fetch('/api/auth/covers?permissions='
        +encodeURIComponent((g.permission||[]).join(',')));
      if(r.ok){ const d=await r.json(); st=!!d.covered; }
      else console.warn('[reader] covers 判定失败：',g.id,r.status);
    }catch(e){ console.warn('[reader] covers 请求失败：',g.id,e); }
    if(seq!==_covSeq) return;         // 面板已重开 → 丢弃过期结果
    g._cover=st;
    paintCoverage(g.id);
  }));
}

/* 权限组：只给组名（细节放 title，悬停可见），不铺权限串 */
let AUTH_OPTIONS_ERR='';        // 菜单取不到时的原因（面板里要能看见，不静默）
function renderAuthPerms(){
  const box=$('auth-perms');
  if(!box) return;
  if(!AUTH_GROUPS.length&&AUTH_OPTIONS_ERR)
    setAuthMsg(AUTH_OPTIONS_ERR,true);
  box.innerHTML=AUTH_GROUPS.map(g=>{
    const req=g.type==='required';
    const checked=(req||g.type==='default')?' checked':'';
    const cls=req?' class="req"':'';
    const tip=(req?'必选\n':'')+(g.permission||[]).join('\n');
    return '<label'+cls+' title="'+esc(tip)+'">'+
      '<input type="checkbox" data-group="'+esc(g.id)+'"'+checked+
      (req?' disabled':'')+'><span><b>'+esc(g.label)+'</b></span>'+
      '<i class="cov" data-group="'+esc(g.id)+'"></i></label>';
  }).join('');
  AUTH_GROUPS.forEach(g=>paintCoverage(g.id));   // 重渲染后恢复标记
}

/* ---------------- 授权面板（右上按钮开合；401 流程会 await 它） ---------------- */
let _authWait=null;                     // {resolve, promise}

function authPanelOpen(){
  const p=$('auth-panel');
  return !!(p&&p.classList.contains('show'));
}

/* 核对码显示：点「申请授权」前只给等长掩码，点击后才亮出真码供人工比对。
   注意：这是**可选**展示件，缺节点时必须静默跳过 —— 绝不能让它的异常
   把 openAuthPanel 挡在 renderAuthPerms 之前（那会表现为「看不到权限组」）。 */
let AUTH_CODE_SHOWN=false;
function paintAuthCode(){
  const el=$('auth-code');
  if(!el) return;
  const n=Math.max(1,AUTH_CODE_LEN||6);
  el.textContent=AUTH_CODE_SHOWN?AUTH_CODE:'·'.repeat(n);
  el.classList.toggle('masked',!AUTH_CODE_SHOWN);
  // 长码在 344px 宽的面板里会顶破边界：<=10 位用最大号，<=24 位中号，
  // 更长走紧凑档（换行由 CSS 的 break-all 兜底，任何位数都不会溢出）。
  el.classList.toggle('mid',n>10&&n<=24);
  el.classList.toggle('compact',n>24);
}

function openAuthPanel(){
  const panel=$('auth-panel');
  if(!panel) return Promise.resolve(false);
  panel.classList.add('show');
  const ap=$('appear-panel');
  if(ap) ap.classList.remove('show');
  setAuthMsg('',false);
  const doBtn=$('auth-do');
  if(doBtn) doBtn.disabled=false;
  AUTH_CODE_SHOWN=false;
  AUTH_CODE=genAuthCode(AUTH_CODE_LEN||6);
  // 先渲染权限组（面板主体），核对码等展示件放后面且各自独立
  renderAuthPerms();
  paintAuthCode();
  loadAuthInfo();
  // 位数以服务端配置为准（幂等；首次打开时可能还没拉过菜单）
  loadAuthOptionsRetry(3).then(()=>{
    AUTH_CODE=AUTH_CODE_LEN>0?genAuthCode(AUTH_CODE_LEN):'';
    const row=$('auth-code-row');
    if(row) row.style.display=AUTH_CODE_LEN>0?'':'none';
    renderAuthPerms();
    paintAuthCode();
    checkAuthCoverage();             // 菜单到位后逐组判定可用性
  });
  if(_authWait) return _authWait.promise;
  let resolve;
  const promise=new Promise(r=>{ resolve=r; });
  _authWait={resolve,promise};
  return promise;
}

function closeAuthPanel(){
  $('auth-panel').classList.remove('show');
  settleAuth(false);
}

function settleAuth(v){
  const w=_authWait;
  _authWait=null;
  if(w) w.resolve(v);
}

function toggleAuthPanel(){
  if(authPanelOpen()) closeAuthPanel(); else openAuthPanel();
}

/* 申请授权：成功 → 强制刷新界面（换新 cookie 重取全部资源） */
async function applyAuth(){
  const ids=[...document.querySelectorAll('#auth-perms input[data-group]')]
    .filter(cb=>cb.checked).map(cb=>cb.dataset.group);
  if(!ids.length){ setAuthMsg('请至少勾选一项',true); return; }
  $('auth-do').disabled=true;
  AUTH_CODE_SHOWN=true;                    // 已提交：亮出核对码，供终端比对
  paintAuthCode();
  setAuthMsg(AUTH_CODE_LEN>0
    ?`请在控制台输入核对码（${AUTH_CODE_LEN} 位）…`:'请在控制台确认（y/N）…',false);
  const payload={groups:ids,client_id:CLIENT_ID};
  if(AUTH_CODE_LEN>0) payload.code=AUTH_CODE;
  try{
    const r=await fetch('/api/auth/request',{
      method:'POST',
      headers:{'Content-Type':'application/json'},
      body:JSON.stringify(payload)
    });
    if(r.ok){ settleAuth(true); location.reload(); return; }
    let msg='HTTP '+r.status;
    try{ const d=await r.json(); if(d&&d.error) msg=d.error; }catch(e){}
    setAuthMsg(msg,true);
    $('auth-do').disabled=false;
  }catch(e){
    setAuthMsg('请求失败：'+e.message,true);
    $('auth-do').disabled=false;
  }
}

/* 撤销授权（revoke @self）：成功后清 cookie → 同样强制刷新界面 */
async function revokeAuth(){
  if(!confirm('撤销当前授权？页面会刷新，需要重新申请。')) return;
  $('auth-revoke').disabled=true;
  setAuthMsg('正在撤销…',false);
  try{
    const r=await fetch('/api/auth/revoke',{method:'POST'});
    if(!r.ok){
      let msg='HTTP '+r.status;
      try{ const d=await r.json(); if(d&&d.error) msg=d.error; }catch(e){}
      setAuthMsg(msg,true);
      $('auth-revoke').disabled=false;
      return;
    }
    AUTH_LAST=false;                 // 主动撤销：别让看门狗再自动弹一次面板
    settleAuth(false);
    location.reload();
  }catch(e){
    setAuthMsg('撤销失败：'+e.message,true);
    const rv=$('auth-revoke');
    if(rv) rv.disabled=false;
  }
}

function setAuthMsg(text,isErr){
  const el=$('auth-msg');
  if(!el){
    if(text&&isErr) console.warn('授权提示:',text);
    return;
  }
  el.textContent=text;
  el.className=isErr?'error':'';
}
