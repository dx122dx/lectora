"use strict";
/* 外观设置：主题 / 字号 / 行距 / 版式 + 侧栏拖动。 */

/* ==================== 阅读设置：换肤 / 字号 / 行距 ==================== */
const LS_APPEAR='lgqm.appearance';
const THEMES=[
  {id:'default', name:'米黄', a:'#f5f2ea', b:'#3b6ea5'},
  {id:'light',   name:'明亮', a:'#ffffff', b:'#2563eb'},
  {id:'green',   name:'护眼', a:'#d9e8d2', b:'#3f7a3a'},
  {id:'dark',    name:'暗黑', a:'#1e2126', b:'#6ea8fe'},
];
const FS_MIN=12, FS_MAX=32, FS_DEFAULT=16;
const LH_DEFAULT=1.9;

const APPEAR=(function(){
  const base={theme:'default', fs:FS_DEFAULT, lh:LH_DEFAULT, wide:false};
  try{
    const saved=JSON.parse(localStorage.getItem(LS_APPEAR)||'{}');
    if(saved && typeof saved==='object') Object.assign(base, saved);
  }catch(e){}
  base.fs=Math.min(FS_MAX, Math.max(FS_MIN, parseInt(base.fs,10)||FS_DEFAULT));
  base.lh=Math.min(2.6, Math.max(1.2, parseFloat(base.lh)||LH_DEFAULT));
  base.wide=!!base.wide;
  if(!THEMES.some(t=>t.id===base.theme)) base.theme='default';
  return base;
})();

function saveAppear(){
  try{ localStorage.setItem(LS_APPEAR, JSON.stringify(APPEAR)); }catch(e){}
}

function applyAppear(){
  const r=document.documentElement;
  r.setAttribute('data-theme', APPEAR.theme);
  r.style.setProperty('--reader-fs', APPEAR.fs+'px');
  r.style.setProperty('--reader-lh', String(APPEAR.lh));
  document.body.classList.toggle('wide', !!APPEAR.wide);

  document.querySelectorAll('#ap-themes .ap-sw').forEach(b=>{
    b.classList.toggle('on', b.dataset.themeId===APPEAR.theme);
  });
  $('ap-wide-off').classList.toggle('on', !APPEAR.wide);
  $('ap-wide-on').classList.toggle('on', !!APPEAR.wide);
  $('ap-fs-val').textContent=APPEAR.fs;
  $('ap-fs-dec').disabled=(APPEAR.fs<=FS_MIN);
  $('ap-fs-inc').disabled=(APPEAR.fs>=FS_MAX);
  $('ap-lh').value=APPEAR.lh;
  $('ap-lh-val').textContent=Number(APPEAR.lh).toFixed(1);
  saveAppear();
}

function changeFs(delta){
  APPEAR.fs=Math.min(FS_MAX, Math.max(FS_MIN, APPEAR.fs+delta));
  applyAppear();
}

function buildAppearPanel(){
  $('ap-themes').innerHTML=THEMES.map(t=>
    `<button class="ap-sw" data-theme-id="${t.id}" title="${t.name}" `+
    `style="background:linear-gradient(135deg, ${t.a} 0 50%, ${t.b} 50% 100%)"></button>`
  ).join('');
  applyAppear();
}

function initAppearEvents(){
  $('ap-themes').addEventListener('click', e=>{
    const b=e.target.closest('.ap-sw');
    if(!b) return;
    APPEAR.theme=b.dataset.themeId;
    applyAppear();
  });
  $('ap-fs-dec').addEventListener('click', ()=>changeFs(-1));
  $('ap-fs-inc').addEventListener('click', ()=>changeFs(1));
  $('ap-fs-reset').addEventListener('click', ()=>{
    APPEAR.fs=FS_DEFAULT; APPEAR.lh=LH_DEFAULT; applyAppear();
  });
  $('ap-lh').addEventListener('input', e=>{
    APPEAR.lh=Math.min(2.6, Math.max(1.2, parseFloat(e.target.value)||LH_DEFAULT));
    applyAppear();
  });
  $('ap-wide-off').addEventListener('click', ()=>{ APPEAR.wide=false; applyAppear(); });
  $('ap-wide-on').addEventListener('click', ()=>{ APPEAR.wide=true; applyAppear(); });

  const panel=$('appear-panel');
  $('btn-appear').addEventListener('click', e=>{
    e.stopPropagation();
    panel.classList.toggle('show');
    if(panel.classList.contains('show')) closeAuthPanel();   // 两个面板互斥
  });
  document.addEventListener('click', e=>{
    if(!panel.classList.contains('show')) return;
    if(e.target.closest('#appear-panel') || e.target.closest('#btn-appear')) return;
    panel.classList.remove('show');
  });
  document.addEventListener('keydown', e=>{
    if(e.key==='Escape') panel.classList.remove('show');
  });

  document.addEventListener('keydown', e=>{
    if(!(e.ctrlKey||e.metaKey)) return;
    if(e.key==='=' || e.key==='+'){ e.preventDefault(); changeFs(1); }
    else if(e.key==='-' || e.key==='_'){ e.preventDefault(); changeFs(-1); }
    else if(e.key==='0'){
      e.preventDefault();
      APPEAR.fs=FS_DEFAULT; APPEAR.lh=LH_DEFAULT; applyAppear();
    }
  });
}

/* ---------------- 侧边栏拖动（拖窄自动隐藏）+ 显示（小屏为抽屉） ---------------- */
const SIDE_HIDE_AT = 110;      // 松手时宽度小于它 → 自动隐藏
function isNarrow(){ return window.matchMedia('(max-width:900px)').matches; }
function closeSideIfNarrow(){
  if(isNarrow()) document.body.classList.add('side-hidden');
}

function initSideResizer(){
const side = $('side');
const resizer = $('side-resizer');
const mask = $('side-mask');
let dragging = false;
let lastW = side.offsetWidth || 340;   // 上次有效宽度（隐藏后由 ▶ 目录 恢复时用）

resizer.addEventListener('mousedown', e => {
  dragging = true;
  resizer.classList.add('dragging');
  document.body.style.cursor = 'col-resize';
  document.body.style.userSelect = 'none';
  e.preventDefault();
});
document.addEventListener('mousemove', e => {
  if (!dragging) return;
  const w = Math.max(0, Math.min(640, e.clientX));
  side.style.width = w + 'px';
  side.classList.toggle('will-hide', w < SIDE_HIDE_AT);   // 拖到阈值内：预览"将隐藏"
});
document.addEventListener('mouseup', () => {
  if (!dragging) return;
  dragging = false;
  resizer.classList.remove('dragging');
  document.body.style.cursor = '';
  document.body.style.userSelect = '';
  const w = side.offsetWidth;
  side.classList.remove('will-hide');
  if (w < SIDE_HIDE_AT) {
    side.style.width = lastW + 'px';      // 恢复原宽度，供 ▶ 目录 再次展开
    document.body.classList.add('side-hidden');
  } else {
    lastW = w;
  }
});
$('btn-side-show').addEventListener('click', () => {
  document.body.classList.remove('side-hidden');
});

// 小屏抽屉：点遮罩关闭；跨断点自动同步（窄屏默认收起）
mask.addEventListener('click', () => document.body.classList.add('side-hidden'));
const mq = window.matchMedia('(max-width:900px)');
const syncNarrow = () => {
  if (mq.matches) document.body.classList.add('side-hidden');
  else document.body.classList.remove('side-hidden');
};
syncNarrow();
if (mq.addEventListener) mq.addEventListener('change', syncNarrow);
else if (mq.addListener) mq.addListener(syncNarrow);
}
