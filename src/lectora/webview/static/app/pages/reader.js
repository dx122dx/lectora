/* 阅读页：侧栏目录树 + 主区（章节/目录/搜索）与页面级事件绑定。 */

import { $ } from 'app/kernel/dom.js';
import { definePage } from 'app/kernel/view.js';

export function createReaderPage({ tree, chapter, dataStream }){
  function bindTree(signal){
    $('tree').addEventListener('click', e=>{
      if(e.target.closest('.selbox')) return;
      const twist=e.target.closest('.twist');
      if(twist && !twist.classList.contains('leaf')){
        tree.toggleNode(twist.closest('.tnode'));
        return;
      }
      const row=e.target.closest('.tnode-row');
      if(row){ tree.onRowClick(row, chapter); }
    },{signal});
    $('tree').addEventListener('change', e=>{
      const cb=e.target.closest('.selbox');
      if(cb) tree.onCheck(cb);
    },{signal});
  }

  function bindMain(signal){
    $('main').addEventListener('click', e=>{
      const crumb=e.target.closest('.crumb-link');
      if(crumb){ e.preventDefault(); chapter.openDir(crumb.dataset.crumbPath||''); return; }

      const vfsLink=e.target.closest('a[data-vfs-path]');
      if(vfsLink){
        e.preventDefault();
        const p=vfsLink.dataset.vfsPath;
        const k=vfsLink.dataset.vfsKind;
        if(k==='dir') chapter.openDir(p); else chapter.openChapter(p);
        return;
      }

      const item=e.target.closest('.dir-item');
      if(item){
        item.dataset.kind==='dir'?chapter.openDir(item.dataset.path):chapter.openChapter(item.dataset.path);
        return;
      }
    },{signal});
  }

  function bindTools(signal){
    $('btn-expand-all').addEventListener('click', ()=>tree.expandAll(), {signal});
    $('btn-collapse-all').addEventListener('click', ()=>tree.collapseAll(), {signal});
    $('search-input').addEventListener('keydown', e=>{
      if(e.key==='Enter'){ e.preventDefault(); chapter.doSearch(); }
      else if(e.key==='Escape'){ e.target.value=''; e.target.blur(); }
    },{signal});
  }

  return definePage({
    id:'reader',
    mount(ctx, params, signal){
      bindTree(signal);
      bindMain(signal);
      bindTools(signal);
      chapter.bind(signal);
      tree.loadTree();
    },
    unmount(){
      chapter.invalidate();
      dataStream.dropFeeds();
      tree.releaseFeeds();
    },
  });
}
