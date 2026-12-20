// SPDX-License-Identifier: AGPL-3.0-only
// SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
/* 授权面板：渲染、交互与等待授权结果。 */

import { $, esc } from 'app/kernel/dom.js';

const COV_TEXT={
  ok:['✓','当前 token 完整覆盖该组全部权限'],
  no:['✗','当前 token 未完整覆盖（有权限不可用，或与否定权限冲突）'],
  none:['—','尚未授权：无法判定'],
  unknown:['?','判定不可用（token 缺「授权管理」这类 @self 权限？）'],
};

export function createAuthPanel({ auth, overlay }){
  let wait=null;                  // {resolve,promise}
  let code='';
  let codeShown=false;

  function panelOpen(){ return overlay.isOpen('auth'); }

  function settle(v){
    const w=wait;
    wait=null;
    if(w) w.resolve(v);
  }

  function setMsg(text,isErr){
    const el=$('auth-msg');
    if(!el){
      if(text&&isErr) console.warn('授权提示:',text);
      return;
    }
    el.textContent=text;
    el.className=isErr?'error':'';
  }

  function fmtTs(ts){
    if(!ts) return '-';
    const d=new Date(ts*1000);
    if(isNaN(d.getTime())) return '-';
    const p=n=>String(n).padStart(2,'0');
    return `${d.getFullYear()}-${p(d.getMonth()+1)}-${p(d.getDate())} `
      +`${p(d.getHours())}:${p(d.getMinutes())}`;
  }

  /* 秒 → 人话（与服务端 _fmt_ttl 同口径） */
  function fmtDur(s){
    s=Math.round(Number(s)||0);
    if(s>=86400) return (s/86400).toFixed(1).replace(/\.0$/,'')+' 天';
    if(s>=3600) return (s/3600).toFixed(1).replace(/\.0$/,'')+' 小时';
    if(s>=60) return Math.round(s/60)+' 分钟';
    return s+' 秒';
  }

  /* 有效期徽标：无过期时间 → 绿色「永不过期」；≤3 天转警示色。
     可续期时看绝对上限：单次有效期会随自动续期不断前移，盯着它只会一直
     显示「快过期」。 */
  function expChip(ts,cap){
    const byCap=!!cap&&(!ts||cap<ts);
    const end=byCap?cap:ts;
    if(!end) return '<span class="ai-chip ai-exp never">永不过期</span>';
    const days=Math.round((end*1000-Date.now())/86400000);
    const label=days>0?(byCap?`最长 ${days} 日后`:`${days} 日后过期`):'即将过期';
    return `<span class="ai-chip ai-exp${days<=3?' warn':''}">${label}</span>`;
  }

  /* 续期徽标：可续 → 单次时长 + 绝对上限；不可续 → 不显示 */
  function renewChip(rn){
    if(!rn||!rn.allowed) return '';
    const cap=rn.max_expires_at?('最长至 '+fmtTs(rn.max_expires_at)):'无绝对上限';
    return '<span class="ai-chip ai-renew">可续期 · 单次 '
      +esc(fmtDur(rn.max_duration))+' · '+esc(cap)+'</span>';
  }

  /* 授权摘要（徽标行）：token 身份（悬停看 kind / 签发 / 过期时刻）+ 权限数
     + 有效期，排版成几枚 chip，好扫读。 */
  function authInfoHtml(){
    const info=auth.info;
    const perms=info.permissions||[];
    const kind=info.kind||'token', name=info.name||'';
    const token=kind+':'+name+':'+('*'.repeat(24));
    const cap=(info.renew&&info.renew.max_expires_at)||0;
    const tip='kind: '+(info.kind||'-')
      +'\nname: '+(info.name||'-')
      +'\n签发: '+fmtTs(info.issued_at)
      +'\n单次过期: '+fmtTs(info.expires_at)
      +(cap?'\n最长至: '+fmtTs(cap):'')
      +'\n（页面会自动续期，单次过期时刻随之前移）';
    const chips=['<span class="ai-chip ai-token" title="'+esc(tip)+'">'
                 +esc(token)+'</span><br>',
                 '<span class="ai-chip">'+perms.length+' 项权限</span>'];
    const exp=expChip(info.expires_at,cap);
    if(exp) chips.push(exp);
    const rn=renewChip(info.renew);
    if(rn) chips.push(rn);
    return chips.join('');
  }

  function coverageState(g){
    if(!auth.info.authorized) return 'none';
    if(g._cover===true) return 'ok';
    if(g._cover===false) return 'no';
    return 'unknown';
  }

  function paintCoverage(gid){
    const el=document.querySelector('#auth-perms .cov[data-group="'+gid+'"]');
    if(!el) return;
    const g=auth.groups.find(x=>x.id===gid)||{};
    const pair=COV_TEXT[coverageState(g)]||COV_TEXT.unknown;
    el.textContent=pair[0];
    el.className='cov '+coverageState(g);
    el.title=pair[1];
  }

  function paintCoverageAll(){
    auth.groups.forEach(g=>paintCoverage(g.id));
  }

  function renderState(){
    const info=auth.info;
    const ok=!!info.authorized;
    const st=$('auth-state');
    if(st){
      st.textContent=ok?'已授权':'未授权';
      st.className=ok?'ok':'off';        // 徽标：绿 = 已授权 / 主题色 = 未授权
    }
    const btn=$('btn-auth');
    if(btn) btn.classList.toggle('need',!ok);
    const rv=$('auth-revoke');
    if(rv) rv.disabled=!ok;
    // 「立即续期」只在当前 token 可续期时可用（不可续时给出按钮标题说明）
    const rn=$('auth-renew');
    if(rn){
      const canRenew=ok&&!!(info.renew&&info.renew.allowed);
      rn.disabled=!canRenew;
      rn.title=canRenew?'':'当前授权不可续期（未授予续期 / 已过期 / 已达上限）';
    }
    const el=$('auth-info');
    if(el) el.innerHTML=ok?authInfoHtml():'尚未授权';
  }

  /* 权限组：只给组名（细节放 title，悬停可见），不铺权限串 */
  function renderPerms(){
    const box=$('auth-perms');
    if(!box) return;
    if(!auth.groups.length&&auth.optionsError)
      setMsg(auth.optionsError,true);
    box.innerHTML=auth.groups.map(g=>{
      const req=g.type==='required';
      const checked=(req||g.type==='default')?' checked':'';
      const cls=req?' class="req"':'';
      const tip=(req?'必选\n':'')+(g.permission||[]).join('\n');
      return '<label'+cls+' title="'+esc(tip)+'">'+
        '<input type="checkbox" data-group="'+esc(g.id)+'"'+checked+
        (req?' disabled':'')+'><span><b>'+esc(g.label)+'</b></span>'+
        '<i class="cov" data-group="'+esc(g.id)+'"></i></label>';
    }).join('');
    auth.groups.forEach(g=>paintCoverage(g.id));   // 重渲染后恢复标记
  }

  /* 核对码显示：点「申请授权」前只给等长掩码，点击后才亮出真码供人工比对。
     这是可选的展示件，缺节点时静默跳过，不能把面板主体挡在后面。 */
  function paintCode(){
    const el=$('auth-code');
    if(!el) return;
    const n=Math.max(1,auth.codeLen||6);
    el.textContent=codeShown?code:'·'.repeat(n);
    el.classList.toggle('masked',!codeShown);
    // 长码在 344px 宽的面板里会顶破边界：<=10 位用最大号，<=24 位中号，
    // 更长走紧凑档（换行由 CSS 的 break-all 兜底，任何位数都不会溢出）。
    el.classList.toggle('mid',n>10&&n<=24);
    el.classList.toggle('compact',n>24);
  }

  function onOpened(){
    setMsg('',false);
    const doBtn=$('auth-do');
    if(doBtn) doBtn.disabled=false;
    codeShown=false;
    code=auth.genCode(auth.codeLen||6);
    // 先渲染权限组（面板主体），核对码等展示件放后面且各自独立
    renderPerms();
    paintCode();
    auth.loadInfo();
    // 位数以服务端配置为准（幂等；首次打开时可能还没拉过菜单）
    auth.loadOptionsRetry(3).then(()=>{
      code=auth.codeLen>0?auth.genCode(auth.codeLen):'';
      const row=$('auth-code-row');
      if(row) row.style.display=auth.codeLen>0?'':'none';
      renderPerms();
      paintCode();
      auth.refreshCoverage();          // 菜单到位后逐组判定可用性
    });
  }

  function onClosed(){
    settle(false);
  }

  function openAndWait(){
    overlay.open('auth');
    if(wait) return wait.promise;
    let resolve;
    const promise=new Promise(r=>{ resolve=r; });
    wait={resolve,promise};
    return promise;
  }

  async function applyAuth(){
    const ids=[...document.querySelectorAll('#auth-perms input[data-group]')]
      .filter(cb=>cb.checked).map(cb=>cb.dataset.group);
    if(!ids.length){ setMsg('请至少勾选一项',true); return; }
    const doBtn=$('auth-do');
    if(doBtn) doBtn.disabled=true;
    codeShown=true;                    // 已提交：亮出核对码，供终端比对
    paintCode();
    setMsg(auth.codeLen>0
      ?`请在控制台输入核对码（${auth.codeLen} 位）…`:'请在控制台确认（y/N）…',false);
    const res=await auth.requestAuth({ groupIds:ids, code });
    if(res.ok){ settle(true); location.reload(); return; }
    setMsg(res.error,true);
    if(doBtn) doBtn.disabled=false;
  }

  /* 撤销授权（revoke @self）：成功后清 cookie → 同样强制刷新界面 */
  async function revokeAuth(){
    if(!confirm('撤销当前授权？页面会刷新，需要重新申请。')) return;
    const rv=$('auth-revoke');
    if(rv) rv.disabled=true;
    setMsg('正在撤销…',false);
    const res=await auth.revoke();
    if(!res.ok){
      setMsg(res.error,true);
      if(rv) rv.disabled=false;
      return;
    }
    settle(false);
    location.reload();
  }

  /* 面板里的手动续期：不可续期时按钮本来就禁用，这里仍兜一层错误提示 */
  async function renewAuthManual(){
    const btn=$('auth-renew');
    if(btn) btn.disabled=true;
    setMsg('正在续期…',false);
    const ok=await auth.renew();
    if(btn) btn.disabled=false;
    if(ok){ setMsg('已续期，过期时间已更新',false); await auth.loadInfo(); }
    else setMsg('续期被拒（未授予续期 / 已过期 / 已达上限）',true);
  }

  auth.subscribe(kind=>{
    if(kind==='info'){
      renderState();
      auth.refreshCoverage();
    }else if(kind==='coverage'){
      if(panelOpen()) paintCoverageAll();
    }
  });

  overlay.register('auth', {
    panel: $('auth-panel'),
    trigger: $('btn-auth'),
    onOpen: onOpened,
    onClose: onClosed,
  });

  const doBtn=$('auth-do');
  if(doBtn) doBtn.addEventListener('click', applyAuth);
  const rv=$('auth-revoke');
  if(rv) rv.addEventListener('click', revokeAuth);
  const rn=$('auth-renew');
  if(rn) rn.addEventListener('click', renewAuthManual);

  return { openAndWait };
}
