/* 唯一入口：装配服务、注册页面与全局事件，启动路由。 */

import { $ } from 'app/kernel/dom.js';
import { createTransport } from 'app/kernel/transport.js';
import { createOverlay } from 'app/domain/overlay.js';
import { createAuth, AUTH_RENEW_MS, AUTH_WATCH_MS } from 'app/domain/auth.js';
import { createAuthPanel } from 'app/domain/auth-panel.js';
import { createAppearance } from 'app/domain/appearance.js';
import { createSelection } from 'app/domain/selection.js';
import { createCounts } from 'app/domain/counts.js';
import { createDataStream } from 'app/domain/data-stream.js';
import { createTree } from 'app/domain/tree.js';
import { createChapter } from 'app/domain/chapter.js';
import { createFormats } from 'app/domain/formats.js';
import { createExport } from 'app/domain/export.js';
import { createReaderPage } from 'app/pages/reader.js';
import { createRouter } from 'app/router.js';

const overlay=createOverlay();

let auth=null;
let authPanel=null;
const transport=createTransport({ authorize:()=>auth.ensureAuth() });

auth=createAuth({
  transport,
  isPanelOpen:()=>overlay.isOpen('auth'),
  promptAuthorization:()=>authPanel.openAndWait(),
});
authPanel=createAuthPanel({ auth, overlay });

const appearance=createAppearance();
overlay.register('appear', {
  panel:$('appear-panel'),
  trigger:$('btn-appear'),
});

const selection=createSelection({ transport });
const counts=createCounts({ transport });
const dataStream=createDataStream({ transport });
const tree=createTree({ dataStream, counts, selection });
const chapter=createChapter({
  transport, dataStream, counts, tree,
  closeSideIfNarrow:()=>appearance.closeSideIfNarrow(),
});
const formats=createFormats({ transport });
const exporter=createExport({
  transport, selection, formats,
  getCurrentSelection:()=>tree.current(),
});

const readerPage=createReaderPage({ tree, chapter, dataStream });
const router=createRouter({ pages:[readerPage], ctx:{} });

/* 构建标识（F12 控制台可见）：入口实际加载的脚本地址带 ?v= 版本号；
   没有版本号 = 浏览器给的是旧缓存副本 → 直接提示硬刷新。 */
const UI_SRCS=[import.meta.url];
console.info('[reader] ui build:', UI_SRCS.join(' ')||'(inline)');
if(UI_SRCS.some(s=>!/\?v=\d+/.test(s)))
  console.warn('[reader] 页面用的是旧缓存脚本（无 ?v= 版本号），请 Ctrl+Shift+R 硬刷新');

appearance.buildPanel();
appearance.initEvents();
appearance.initSideResizer();
exporter.initEvents();

router.start('reader');
formats.load().catch(e=>console.warn('[reader] 格式列表加载失败：',e));
auth.ensureAuth().catch(e=>console.warn('[reader] 授权检查失败：',e));
auth.loadInfo();                    // 授权按钮的状态/高亮
auth.renew();                       // 打开页面先续一次 token
setInterval(()=>{ auth.renew(); }, AUTH_RENEW_MS);
setInterval(()=>{ auth.watch(); }, AUTH_WATCH_MS);
document.addEventListener('visibilitychange', ()=>{
  if(!document.hidden) auth.watch();     // 回到前台先探一次
});
