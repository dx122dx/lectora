// SPDX-License-Identifier: AGPL-3.0-only
// SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
/* 页面契约与取消信号辅助。 */

export function abortError(){
  const e=new Error('已取消');
  e.name='AbortError';
  return e;
}

export function isAbortError(e){
  return !!e&&(e.name==='AbortError'||e.code===20);
}

export function definePage(page){
  if(!page||typeof page.mount!=='function'||typeof page.unmount!=='function')
    throw new TypeError('页面必须提供 mount 与 unmount');
  return page;
}
