"use strict";
/* 初始化：事件绑定与启动序列（唯一允许顶层启动动作的文件）。 */

$('tree').addEventListener('click', e=>{
  if(e.target.closest('.selbox')) return;
  const twist=e.target.closest('.twist');
  if(twist && !twist.classList.contains('leaf')){
    toggleNode(twist.closest('.tnode'));
    return;
  }
  const row=e.target.closest('.tnode-row');
  if(row){ onRowClick(row); }
});

$('tree').addEventListener('change', e=>{
  const cb=e.target.closest('.selbox');
  if(cb) onCheck(cb);
});

$('main').addEventListener('click', e=>{
  const crumb=e.target.closest('.crumb-link');
  if(crumb){ e.preventDefault(); openDir(crumb.dataset.crumbPath||''); return; }

  const vfsLink=e.target.closest('a[data-vfs-path]');
  if(vfsLink){
    e.preventDefault();
    const p=vfsLink.dataset.vfsPath;
    const k=vfsLink.dataset.vfsKind;
    if(k==='dir') openDir(p); else openChapter(p);
    return;
  }

  const item=e.target.closest('.dir-item');
  if(item){
    item.dataset.kind==='dir'?openDir(item.dataset.path):openChapter(item.dataset.path);
    return;
  }
});

/* 构建标识：打印页面实际加载的脚本地址；缺 ?v= 说明是旧缓存副本。 */
const UI_SRCS=uiScriptSources();
console.info('[reader] ui build:', UI_SRCS.join(' ')||'(inline)');
if(UI_SRCS.some(s=>!/\?v=\d+/.test(s)))
  console.warn('[reader] 页面用的是旧缓存脚本（无 ?v= 版本号），请 Ctrl+Shift+R 硬刷新');

/* ---------------- 初始化 ---------------- */
$('btn-expand-all').addEventListener('click',expandAll);
$('btn-collapse-all').addEventListener('click',collapseAll);
$('search-input').addEventListener('keydown',e=>{
  if(e.key==='Enter'){ e.preventDefault(); doSearch(); }
  else if(e.key==='Escape'){ e.target.value=''; e.target.blur(); }
});
$('btn-export').addEventListener('click',openExportPanel);
$('btn-cancel').addEventListener('click',()=>$('mask').classList.remove('show'));
$('mask').addEventListener('click',e=>{if(e.target.id==='mask')$('mask').classList.remove('show');});
$('btn-do').addEventListener('click',doExport);

$('btn-auth').addEventListener('click',toggleAuthPanel);
$('auth-do').addEventListener('click',applyAuth);
$('auth-revoke').addEventListener('click',revokeAuth);
$('auth-renew').addEventListener('click',renewAuthManual);
document.addEventListener('click',e=>{
  if(!authPanelOpen()) return;
  if(e.target.closest('#auth-panel')||e.target.closest('#btn-auth')) return;
  closeAuthPanel();                 // 点面板外 = 关闭
});
document.addEventListener('keydown',e=>{
  if(e.key==='Escape'&&authPanelOpen()) closeAuthPanel();
});

buildAppearPanel();
initAppearEvents();
initSideResizer();

loadTree();
loadFormats();
ensureAuth();
loadAuthInfo();                     // 授权按钮的状态/高亮

renewAuth();                        // 打开页面先续一次 token
setInterval(renewAuth,AUTH_RENEW_MS);
setInterval(watchAuthState,AUTH_WATCH_MS);   // 状态翻转自动处理
document.addEventListener('visibilitychange',()=>{
  if(!document.hidden) watchAuthState();     // 回到前台先探一次
});
