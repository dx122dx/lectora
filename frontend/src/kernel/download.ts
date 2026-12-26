// SPDX-License-Identifier: AGPL-3.0-only
// SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
/* 任务产物下载：按 kind/key/文件名取流式 Blob 并触发浏览器保存。 */

import type { Transport } from './transport';

export async function downloadTaskFile(
  transport: Transport,
  kind: string,
  key: string,
  name: string,
  notify: (message: string) => void = (message) => alert(message),
): Promise<boolean> {
  try {
    const uri =
      'get://task/item/' +
      encodeURIComponent(kind) +
      '/' +
      encodeURIComponent(key) +
      '/' +
      encodeURIComponent(name);
    const path = '/api/uri?uri=' + encodeURIComponent(uri);
    const r = await transport.get(path);
    if (!r.ok) throw new Error('HTTP ' + r.status);
    const blob = await r.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = name;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 4000);
    return true;
  } catch (err) {
    const message = err instanceof Error ? err.message : String(err);
    notify('下载失败：' + message);
    return false;
  }
}
