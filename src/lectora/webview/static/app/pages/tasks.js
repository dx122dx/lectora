// SPDX-License-Identifier: AGPL-3.0-only
// SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
/* 任务页：独立页面装配（内容目标选择器、任务列表与新建任务表单）。 */

import { $ } from 'app/kernel/dom.js';
import { definePage } from 'app/kernel/view.js';
import { createTasksDomain } from 'app/domain/tasks.js';
import { createTaskForm } from 'app/domain/task-form.js';
import { createContentPicker } from 'app/domain/content-picker.js';

export function createTasksPage({ transport }){
  const picker=createContentPicker({ transport });
  const domain=createTasksDomain({ transport });
  const form=createTaskForm({
    transport,
    openTargetPicker:opts=>picker.open(opts),
    onCreated:()=>{ domain.refreshNow(); },
  });

  return definePage({
    id:'tasks',
    mount(ctx, params, signal){
      document.body.dataset.page='tasks';
      $('btn-back-reader').addEventListener('click',()=>{
        window.location.hash='#/reader';
      },{signal});
      form.start(signal);
      domain.start(signal);
    },
    unmount(){
      picker.close(null);
      form.stop();
      domain.stop();
      document.body.dataset.page='reader';
    },
  });
}
