// SPDX-License-Identifier: AGPL-3.0-only
// SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
/* DOM 基础工具：按 id 取元素、HTML 转义、下一帧。 */

export const $ = id => document.getElementById(id);

export function esc(s){
  return String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
}

export function nextFrame(){
  return new Promise(r=>requestAnimationFrame(()=>r()));
}
