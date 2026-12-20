// SPDX-License-Identifier: AGPL-3.0-only
// SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
/* 面板协调：互斥显示、点面板外关闭、Esc 关闭。 */

export function createOverlay(){
  const entries=new Map();

  function panelOf(name){ const e=entries.get(name); return e&&e.panel; }

  function isOpen(name){
    const el=panelOf(name);
    return !!(el&&el.classList.contains('show'));
  }

  function isInside(e, entry, target){
    if(entry.panel&&entry.panel.contains(target)) return true;
    if(entry.trigger&&entry.trigger.contains(target)) return true;
    if(e.target&&e.target.closest&&entry.trigger&&e.target.closest('#'+entry.trigger.id)) return true;
    return false;
  }

  function close(name){
    const e=entries.get(name);
    if(!e||!e.panel||!e.panel.classList.contains('show')) return;
    e.panel.classList.remove('show');
    if(e.onClose) e.onClose();
  }

  function open(name){
    const e=entries.get(name);
    if(!e||!e.panel) return;
    for(const [other, oe] of entries){
      if(other!==name&&oe.panel&&oe.panel.classList.contains('show')) close(other);
    }
    e.panel.classList.add('show');
    if(e.onOpen) e.onOpen();
  }

  function toggle(name){
    if(isOpen(name)) close(name); else open(name);
  }

  function register(name, { panel, trigger, onOpen, onClose } = {}){
    const entry={panel,trigger:trigger||null,onOpen:onOpen||null,onClose:onClose||null};
    entries.set(name, entry);
    if(trigger){
      trigger.addEventListener('click', e=>{
        e.stopPropagation();
        toggle(name);
      });
    }
    return entry;
  }

  document.addEventListener('click', e=>{
    for(const [name, entry] of entries){
      if(!isOpen(name)) continue;
      if(isInside(e, entry, e.target)) continue;
      close(name);
    }
  });

  document.addEventListener('keydown', e=>{
    if(e.key!=='Escape') return;
    for(const name of entries.keys()){
      if(isOpen(name)) close(name);
    }
  });

  return { register, open, close, toggle, isOpen };
}
