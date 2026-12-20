// SPDX-License-Identifier: AGPL-3.0-only
// SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
/* 取消信号辅助。 */

export function abortError(): Error {
  const e = new Error('已取消');
  e.name = 'AbortError';
  return e;
}

export function isAbortError(e: unknown): boolean {
  if (!e || typeof e !== 'object') return false;
  const err = e as { name?: unknown; code?: unknown };
  return err.name === 'AbortError' || err.code === 20;
}
