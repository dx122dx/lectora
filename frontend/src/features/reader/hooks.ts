// SPDX-License-Identifier: AGPL-3.0-only
// SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
/* 流式数据 React 订阅 hooks。 */

import { useCallback, useEffect, useSyncExternalStore } from 'react';
import type { SearchHit, TreeNode } from '../../api/types';
import { useServices } from '../../services/ServicesContext';
import { nodeFeedKey, type NodeStreamState } from './dataStream';

function emptyState<T>(key: string): NodeStreamState<T> {
  return {
    key,
    items: [],
    total: 0,
    head: null,
    done: false,
    error: null,
    running: false,
  };
}

export function useNodeStream(path: string, enabled = true): NodeStreamState<TreeNode> {
  const { dataStream } = useServices();
  const key = nodeFeedKey(path);
  const subscribe = useCallback(
    (cb: () => void) => (enabled ? dataStream.subscribe(key, cb) : () => undefined),
    [dataStream, key, enabled],
  );
  const getSnapshot = useCallback(
    () => (enabled ? dataStream.getVersion(key) : 0),
    [dataStream, key, enabled],
  );
  useSyncExternalStore(subscribe, getSnapshot);

  useEffect(() => {
    if (enabled) dataStream.ensureNodeStream(path);
  }, [dataStream, path, enabled]);

  return dataStream.peek<TreeNode>(key) ?? emptyState<TreeNode>(key);
}

export function useSearchStream(q: string, enabled = true): NodeStreamState<SearchHit> {
  const { dataStream } = useServices();
  const key = 'search:' + q;
  const subscribe = useCallback(
    (cb: () => void) => (enabled ? dataStream.subscribe(key, cb) : () => undefined),
    [dataStream, key, enabled],
  );
  const getSnapshot = useCallback(
    () => (enabled ? dataStream.getVersion(key) : 0),
    [dataStream, key, enabled],
  );
  useSyncExternalStore(subscribe, getSnapshot);

  useEffect(() => {
    if (enabled) dataStream.ensureSearchStream(q);
  }, [dataStream, q, enabled]);

  return dataStream.peek<SearchHit>(key) ?? emptyState<SearchHit>(key);
}
