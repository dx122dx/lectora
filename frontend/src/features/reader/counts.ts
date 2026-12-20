// SPDX-License-Identifier: AGPL-3.0-only
// SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
/* 目录计数：进入视口才求值 + 批量合并 + 节点级缓存。 */

import type { Api } from '../../api/client';

export type CountRoot = 'tree' | 'main';

interface Waiter {
  el: Element;
  cb: (n: number) => void;
}

export interface CountsStore {
  get(path: string): number | undefined;
  observe(el: Element, path: string, root: CountRoot, cb: (n: number) => void): () => void;
}

export function createCounts({ api }: { api: Api }): CountsStore {
  const resolved = new Map<string, number>();
  const seen = new Set<string>();
  const pending = new Set<string>();
  const waiters = new Map<string, Set<Waiter>>();
  const observed = new Map<Element, { path: string; root: CountRoot }>();
  const observers = new Map<CountRoot, IntersectionObserver>();
  let timer: ReturnType<typeof setTimeout> | undefined;

  function notify(path: string, value: number) {
    resolved.set(path, value);
    const set = waiters.get(path);
    if (set) {
      waiters.delete(path);
      for (const w of set) {
        try {
          w.cb(value);
        } catch {
          // 单个徽标更新失败不影响同路径其他徽标。
        }
      }
    }
  }

  function scheduleFlush() {
    if (timer) return;
    timer = setTimeout(() => {
      timer = undefined;
      void flush();
    }, 120);
  }

  async function flush() {
    const paths = [...pending];
    pending.clear();
    if (!paths.length) return;
    try {
      const data = await api.getCounts(paths);
      for (const p of paths) {
        const c = data.counts?.[p];
        if (c === undefined || c === null) {
          seen.delete(p);
          continue;
        }
        notify(p, c);
      }
    } catch {
      for (const p of paths) seen.delete(p);
    }
  }

  function observerFor(root: CountRoot): IntersectionObserver | null {
    const existing = observers.get(root);
    if (existing) return existing;
    const rootId = root === 'tree' ? 'tree' : 'main';
    const rootEl = document.getElementById(rootId);
    if (!rootEl || typeof IntersectionObserver === 'undefined') return null;
    const io = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          if (!entry.isIntersecting) continue;
          io.unobserve(entry.target);
          const info = observed.get(entry.target);
          if (!info) continue;
          observed.delete(entry.target);
          if (seen.has(info.path) || resolved.has(info.path)) continue;
          seen.add(info.path);
          pending.add(info.path);
          if (pending.size) scheduleFlush();
        }
      },
      { root: rootEl, rootMargin: '220px 0px' },
    );
    observers.set(root, io);
    return io;
  }

  return {
    get(path) {
      return resolved.get(path);
    },
    observe(el, path, root, cb) {
      const cached = resolved.get(path);
      if (cached !== undefined) {
        cb(cached);
        return () => undefined;
      }
      let set = waiters.get(path);
      if (!set) {
        set = new Set();
        waiters.set(path, set);
      }
      const waiter: Waiter = { el, cb };
      set.add(waiter);
      const io = observerFor(root);
      if (io) {
        observed.set(el, { path, root });
        io.observe(el);
      }
      return () => {
        set?.delete(waiter);
        if (set && !set.size) waiters.delete(path);
        const info = observed.get(el);
        if (info) {
          observed.delete(el);
          observers.get(info.root)?.unobserve(el);
        }
      };
    },
  };
}
