// SPDX-License-Identifier: AGPL-3.0-only
// SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
/* NDJSON 逐行读取（纯解析，不含业务）。 */

import { abortError } from './view';

export interface StreamHandlers<T, H = unknown> {
  onHead?: (head: H) => void;
  onItem?: (item: T) => void;
}

export async function readNdjson<T, H = unknown>(
  response: Response,
  handlers: StreamHandlers<T, H>,
  { signal }: { signal?: AbortSignal } = {},
): Promise<void> {
  const r = response;
  if (!r.body || !r.body.getReader) {
    throw new Error('浏览器不支持流式读取，请强刷页面');
  }
  const reader = r.body.getReader();
  const dec = new TextDecoder('utf-8');
  let buf = '';
  for (;;) {
    if (signal?.aborted) {
      try {
        await reader.cancel();
      } catch {
        // 取消时忽略底层异常，仍按取消语义返回。
      }
      throw abortError();
    }
    const rd = await reader.read();
    if (rd.done) break;
    buf += dec.decode(rd.value, { stream: true });
    let nl: number;
    while ((nl = buf.indexOf('\n')) >= 0) {
      const raw = buf.slice(0, nl).trim();
      buf = buf.slice(nl + 1);
      if (!raw) continue;
      let obj: Record<string, unknown>;
      try {
        obj = JSON.parse(raw) as Record<string, unknown>;
      } catch {
        throw new Error('流数据解析失败');
      }
      if (typeof obj.error === 'string') throw new Error(obj.error);
      if (obj.done) continue;
      if (obj.total !== undefined || obj.root !== undefined) {
        handlers.onHead?.(obj as H);
        continue;
      }
      handlers.onItem?.(obj as T);
    }
  }
}
