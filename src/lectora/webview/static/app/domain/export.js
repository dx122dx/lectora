/* 导出：面板开合、请求提交、任务进度轮询与产物下载。 */

import { $, esc } from 'app/kernel/dom.js';
import { isAbortError } from 'app/kernel/view.js';
import { pollTask } from 'app/kernel/task.js';

export function createExport({ transport, selection, formats, getCurrentSelection }){
  function openExportPanel(){
    const cur=getCurrentSelection?getCurrentSelection():{path:null,kind:null};
    if(selection.size()===0 && cur.path!==null){
      selection.set(cur.path,{path:cur.path,kind:cur.kind});
      document.querySelectorAll('#tree .selbox').forEach(cb=>{
        if(cb.dataset.path===cur.path) cb.checked=true;
      });
      selection.updateCount();
    }
    selection.updateCount();
    $('export-result').innerHTML='';
    $('export-result').className='';
    $('exp-progress').style.display='none';
    $('mask').classList.add('show');
  }

  async function doExport(){
    if(selection.size()===0){
      $('export-result').textContent='请先勾选要导出的内容';
      $('export-result').className='error';
      return;
    }
    const f=formats.byName($('exp-format').value);
    const payload=formats.buildPayload({
      targets:selection.entries(),
      format:f.name,
      name:$('exp-name').value.trim(),
    });
    const btn=$('btn-do'); btn.disabled=true;
    $('export-result').textContent='正在创建导出任务…';
    $('export-result').className='';
    $('exp-progress').style.display='';
    $('exp-progress-fill').style.width='0%';
    $('exp-progress-text').textContent='准备中…';
    try{
      const data=await transport.postJson('/api/export', payload, {authRetry:false});
      await pollExport(data.task_id);
    }catch(err){
      if(isAbortError(err)) return;
      $('export-result').textContent='✘ '+err.message;
      $('export-result').className='error';
      $('exp-progress').style.display='none';
    }finally{
      btn.disabled=false;
    }
  }

  async function pollExport(taskId){
    const res=$('export-result');
    let running=false;
    // 第一次收到 running 就把结果行换成「正在导出」—— 还停在发起时
    // 那句「正在创建」的文案上，会让人以为任务卡在创建阶段。
    const s=await pollTask(
      signal=>transport.getJson('/api/task?kind=export&key='+encodeURIComponent(taskId),{signal}),
      { intervalMs:400, onState:st=>{
        if(st.state!=='running') return;
        if(!running){ running=true; res.textContent='正在导出…'; res.className=''; }
        const pct=st.total?st.done*100/st.total:0;
        $('exp-progress-fill').style.width=pct.toFixed(1)+'%';
        $('exp-progress-text').textContent=`正在导出 ${st.done}/${st.total}：${st.current||''}`;
      }});
    $('exp-progress').style.display='none';
    if(s.state==='done'){
      const names=Object.keys(s.files||{});
      $('export-result').innerHTML='✔ 已生成：'+
        names.map(x=>` <a class="dl" data-task="${esc(taskId)}" data-file="${esc(x)}">⬇ ${esc(x)}</a>`).join(' ');
      $('export-result').className='ok';
      $('export-result').querySelectorAll('a.dl').forEach(a=>{
        a.addEventListener('click',e=>{
          e.preventDefault();
          downloadFile(a.dataset.task,a.dataset.file);
        });
      });
      return;
    }
    if(s.state==='cancelled') throw new Error('导出已取消');
    throw new Error(s.error||'导出失败');
  }

  async function downloadFile(taskId,name){
    try{
      const r=await transport.get('/tasks/export/'+encodeURIComponent(taskId)
                                   +'/'+encodeURIComponent(name));
      if(!r.ok) throw new Error('HTTP '+r.status);
      const blob=await r.blob();
      const url=URL.createObjectURL(blob);
      const a=document.createElement('a');
      a.href=url; a.download=name;
      document.body.appendChild(a); a.click(); a.remove();
      setTimeout(()=>URL.revokeObjectURL(url),4000);
    }catch(err){
      alert('下载失败：'+err.message);
    }
  }

  function initEvents(){
    $('btn-export').addEventListener('click',openExportPanel);
    $('btn-cancel').addEventListener('click',()=>$('mask').classList.remove('show'));
    $('mask').addEventListener('click',e=>{
      if(e.target.id==='mask') $('mask').classList.remove('show');
    });
    $('btn-do').addEventListener('click',doExport);
  }

  return { initEvents, openExportPanel, doExport, pollExport, downloadFile };
}
