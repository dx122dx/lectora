// SPDX-License-Identifier: AGPL-3.0-only
// SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
/* 流式列表：按批渐进渲染，底部哨兵触发续载与错误重试。 */

import {
  Fragment,
  useCallback,
  useEffect,
  useRef,
  useState,
  type ReactNode,
} from 'react';
import { FEED_BATCH, type DataStream, type NodeStreamState } from './dataStream';

export interface StreamListProps<T> {
  state: NodeStreamState<T>;
  dataStream: DataStream;
  root: 'tree' | 'main';
  rowKey: (item: T, index: number) => string;
  row: (item: T, index: number) => ReactNode;
  revealPath?: string | null;
  onReveal?: (path: string) => void;
}

export function StreamList<T>({
  state,
  dataStream,
  root,
  rowKey,
  row,
  revealPath,
  onReveal,
}: StreamListProps<T>) {
  const [progress, setProgress] = useState<{ key: string; shown: number }>({
    key: state.key,
    shown: FEED_BATCH,
  });
  const sentinelRef = useRef<HTMLDivElement>(null);

  const baseShown = progress.key === state.key ? progress.shown : FEED_BATCH;
  const targetIndex = revealPath
    ? state.items.findIndex((item) => (item as { path?: string }).path === revealPath)
    : -1;
  const shown = Math.max(baseShown, targetIndex >= 0 ? targetIndex + 1 : 0);
  const itemCount = state.items.length;

  const advance = useCallback(() => {
    setProgress((prev) => {
      const cur = prev.key === state.key ? prev.shown : FEED_BATCH;
      if (cur >= itemCount) return prev;
      return { key: state.key, shown: Math.min(itemCount, cur + FEED_BATCH) };
    });
  }, [state.key, itemCount]);

  useEffect(() => {
    const el = sentinelRef.current;
    if (!el) return;
    if (typeof IntersectionObserver === 'undefined') return;
    if (state.done && shown >= state.items.length) return;
    const rootEl = document.getElementById(root === 'tree' ? 'tree' : 'main');
    const io = new IntersectionObserver(
      (entries) => {
        if (!entries.some((e) => e.isIntersecting)) return;
        advance();
      },
      { root: rootEl, rootMargin: '400px 0px' },
    );
    io.observe(el);
    return () => io.disconnect();
  }, [shown, state.items.length, state.done, state.key, root, advance]);

  useEffect(() => {
    if (!revealPath || targetIndex < 0 || shown < targetIndex + 1) return;
    onReveal?.(revealPath);
  }, [revealPath, targetIndex, shown, onReveal]);

  const shownItems = state.items.slice(0, shown);
  const showError = Boolean(state.error) && !state.running;
  const doneVisible = shown >= state.items.length && state.done;
  const needAuth = String(state.error ?? '').includes('未授权');

  return (
    <>
      {shownItems.map((item, idx) => (
        <Fragment key={rowKey(item, idx)}>{row(item, idx)}</Fragment>
      ))}
      <div
        ref={sentinelRef}
        className="feed-more"
        style={doneVisible ? { display: 'none' } : undefined}
      >
        {showError ? (
          <button
            type="button"
            className="more-btn feed-retry"
            onClick={() => dataStream.retry(state.key)}
          >
            {needAuth ? '需要授权，点击申请' : '加载失败，点击重试'}
          </button>
        ) : doneVisible ? (
          ''
        ) : shown < state.items.length ? (
          '…'
        ) : (
          '正在加载…'
        )}
      </div>
    </>
  );
}
