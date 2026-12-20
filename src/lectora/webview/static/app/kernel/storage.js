// SPDX-License-Identifier: AGPL-3.0-only
// SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
/* 本地存储封装：读写失败或内容非法时静默回退。 */

export function readJson(key, fallback){
  try{
    const raw=localStorage.getItem(key);
    if(raw===null||raw===undefined) return fallback;
    return JSON.parse(raw);
  }catch(e){
    return fallback;
  }
}

export function writeJson(key, value){
  try{
    localStorage.setItem(key, JSON.stringify(value));
  }catch(e){}
}
