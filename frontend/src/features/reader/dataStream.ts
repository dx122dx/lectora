// SPDX-License-Identifier: AGPL-3.0-only
// SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
/* 节点流缓存 + 订阅式 feed：一条 NDJSON 流进缓存，多个视图共享订阅。 */

import type { Api } from '../../api/client';
import type { SearchHit, StreamHead, TreeNode } from '../../api/types';
import type { RequestOptions } from '../../kernel/transport';

export const FEED_BATCH = 80;

export interface NodeStreamState<T = TreeNode> {
  key: string;
  items: T[];
  total: number;
  head: StreamHead | null;
  done: boolean;
  error: string | null;
  running: boolean;
}

type BuildFn = (
  offset: number,
  handlers: {
    onHead: (head: StreamHead) => void;
    onItem: (item: TreeNode | SearchHit) => void;
  },
  opts?: RequestOptions,
) => Promise<void>;

interface InternalState<T = TreeNode | SearchHit> extends NodeStreamState<T> {
  build: BuildFn;
  subs: Set<() => void>;
  version: number;
}

export interface DataStream {
  nodeFeedKey(path: string): string;
  peek<T = TreeNode>(key: string): NodeStreamState<T> | undefined;
  getVersion(key: string): number;
  subscribe(key: string, fn: () => void): () => void;
  ensureNodeStream(path: string): NodeStreamState<TreeNode>;
  ensureSearchStream(q: string): NodeStreamState<SearchHit>;
  retry(key: string): void;
  waitUntil<T = TreeNode>(
    key: string,
    predicate: (st: NodeStreamState<T>) => boolean,
    signal?: AbortSignal,
  ): Promise<boolean>;
  waitForNodeItem(
    parentPath: string,
    childPath: string,
    signal?: AbortSignal,
  ): Promise<boolean>;
}

export function nodeFeedKey(path: string): string {
  return path ? `node:${path}` : 'tree';
}

export function createDataStream({ api }: { api: Api }): DataStream {
  const cache = new Map<string, InternalState<TreeNode | SearchHit>>();

  function notify(st: InternalState<TreeNode | SearchHit>) {
    st.version += 1;
    for (const fn of [...st.subs]) {
      try {
        fn();
      } catch {
        // 单个订阅者异常不阻断其余订阅者。
      }
    }
  }

  function ensure(
    key: string,
    build: BuildFn,
  ): InternalState<TreeNode | SearchHit> {
    let st = cache.get(key);
    if (!st) {
      st = {
        key,
        items: [],
        total: 0,
        head: null,
        done: false,
        error: null,
        running: false,
        build,
        subs: new Set(),
        version: 0,
      };
      cache.set(key, st);
    } else {
      st.build = build;
    }
    if (!st.done && !st.running) pump(st);
    return st;
  }

  function pump(st: InternalState<TreeNode | SearchHit>) {
    st.running = true;
    st.error = null;
    notify(st);
    const onHead = (h: StreamHead) => {
      st.head = h;
      if (typeof h.total === 'number') st.total = h.total;
      notify(st);
    };
    const onItem = (it: TreeNode | SearchHit) => {
      st.items.push(it);
      notify(st);
    };
    st.build(st.items.length, { onHead, onItem })
      .then(() => {
        st.done = true;
        st.running = false;
        notify(st);
      })
      .catch((e: unknown) => {
        st.running = false;
        st.error = e instanceof Error ? e.message : String(e);
        notify(st);
      });
  }

  function ensureNodeStream(path: string): NodeStreamState<TreeNode> {
    const key = nodeFeedKey(path);
    return ensure(key, (offset, handlers, opts) =>
      api.openChildrenRows(path, offset, handlers, opts),
    ) as NodeStreamState<TreeNode>;
  }

  function ensureSearchStream(q: string): NodeStreamState<SearchHit> {
    const key = 'search:' + q;
    return ensure(key, (offset, handlers, opts) =>
      api.openSearchRows(q, offset, handlers, opts),
    ) as NodeStreamState<SearchHit>;
  }

  function waitUntil<T = TreeNode>(
    key: string,
    predicate: (st: NodeStreamState<T>) => boolean,
    signal?: AbortSignal,
  ): Promise<boolean> {
    return new Promise((resolve) => {
      let settled = false;
      const finish = (value: boolean) => {
        if (settled) return;
        settled = true;
        unsub();
        if (signal) signal.removeEventListener('abort', onAbort);
        resolve(value);
      };
      const check = () => {
        const cur = cache.get(key) as unknown as NodeStreamState<T> | undefined;
        if (cur && predicate(cur)) finish(true);
      };
      const onAbort = () => finish(false);
      const unsub = subscribe(key, check);
      if (signal) {
        if (signal.aborted) {
          finish(false);
          return;
        }
        signal.addEventListener('abort', onAbort, { once: true });
      }
      check();
    });
  }

  function subscribe(key: string, fn: () => void): () => void {
    let st = cache.get(key);
    if (!st) {
      st = {
        key,
        items: [],
        total: 0,
        head: null,
        done: false,
        error: null,
        running: false,
        build: () => Promise.resolve(),
        subs: new Set(),
        version: 0,
      };
      cache.set(key, st);
    }
    st.subs.add(fn);
    return () => {
      st.subs.delete(fn);
    };
  }

  return {
    nodeFeedKey,
    peek<T = TreeNode>(key: string) {
      return cache.get(key) as unknown as NodeStreamState<T> | undefined;
    },
    getVersion(key: string) {
      return cache.get(key)?.version ?? 0;
    },
    subscribe,
    ensureNodeStream,
    ensureSearchStream,
    retry(key: string) {
      const st = cache.get(key);
      if (!st || !st.error) return;
      st.error = null;
      pump(st);
    },
    waitUntil,
    async waitForNodeItem(parentPath: string, childPath: string, signal?: AbortSignal) {
      const state = ensureNodeStream(parentPath);
      await waitUntil<TreeNode>(
        state.key,
        (st) =>
          st.items.some((x) => x.path === childPath) ||
          Boolean(st.error) ||
          Boolean(st.done),
        signal,
      );
      const cur = cache.get(state.key) as unknown as NodeStreamState<TreeNode> | undefined;
      return Boolean(cur?.items.some((x) => x.path === childPath));
    },
  };
}
