// SPDX-License-Identifier: AGPL-3.0-only
// SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
/* 任务轮询工具：placeholder 延迟加载与导出任务共用节拍与取消信号。 */

import { abortError } from './view';

export const TASK_POLL_MS = 400;

export function sleep(ms: number, signal?: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      reject(abortError());
      return;
    }
    const onAbort = () => {
      clearTimeout(timer);
      reject(abortError());
    };
    if (signal) signal.addEventListener('abort', onAbort, { once: true });
    const timer = setTimeout(() => {
      if (signal) signal.removeEventListener('abort', onAbort);
      resolve();
    }, ms);
  });
}

export async function pollTask<T extends { state?: string }>(
  read: (signal?: AbortSignal) => Promise<T>,
  { intervalMs = TASK_POLL_MS, signal, onState }: {
    intervalMs?: number;
    signal?: AbortSignal;
    onState?: (st: T) => void;
  } = {},
): Promise<T> {
  for (;;) {
    if (signal?.aborted) throw abortError();
    const st = await read(signal);
    if (onState) onState(st);
    if (st.state !== 'running') return st;
    await sleep(intervalMs, signal);
  }
}
