"use strict";
/* 基础层：全局状态、DOM 助手、统一请求包装。 */

const $=id=>document.getElementById(id);

let ROOT=null, FORMATS=[], curSel={path:null,kind:null};
const selection=new Map();
let chapterSeq=0;

function esc(s){return String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));}

/* 构建标识（F12 控制台可见）：页面**实际加载**的脚本地址。
   index.html 里的脚本地址由服务端写成 /static/xxx.js?v=<mtime>，因此
   没有 ?v= 号 = 浏览器给的是旧缓存副本 → 直接提示硬刷新，不再靠猜。
   拆成多个脚本后由 99-init.js 统一汇总（那时所有标签都解析完了）。 */
function uiScriptSources(){
  return [...document.querySelectorAll('script[src]')].map(s=>s.src);
}

/* 统一请求包装：数据端点返回 401 就走授权确认流程（单飞），
   拿到授权后自动重试一次原请求。
   前端不做任何"是否授权"的判断 —— 那是服务端 resolve 的事，
   这里只把 401 翻译成"去申请一次"。 */
async function apiFetch(url,opts){
  const r=await fetch(url,opts);
  if(r.status!==401) return r;
  const ok=await ensureAuth();
  if(!ok) throw new Error('未授权：请先在授权面板申请');
  return fetch(url,opts);
}
