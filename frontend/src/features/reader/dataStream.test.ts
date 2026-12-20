import { describe, expect, it, vi } from 'vitest';
import type { Api } from '../../api/client';
import type { StreamHead, TreeNode } from '../../api/types';
import { createDataStream } from './dataStream';

function makeApi(overrides: Partial<Api>): Api {
  return overrides as unknown as Api;
}

describe('dataStream', () => {
  it('同一节点流在途时复用请求，条目与 head 增量到达', async () => {
    let resolveStream!: () => void;
    const openChildrenRows = vi.fn(
      (_path: string, _offset: number, handlers: { onHead?: (h: StreamHead) => void; onItem?: (item: TreeNode) => void }) => {
        handlers.onHead?.({ total: 2 });
        handlers.onItem?.({ path: 'a', kind: 'dir', title: 'A' });
        return new Promise<void>((resolve) => {
          resolveStream = resolve;
        });
      },
    );
    const ds = createDataStream({ api: makeApi({ openChildrenRows }) });

    const first = ds.ensureNodeStream('');
    const second = ds.ensureNodeStream('');
    expect(first).toBe(second);
    expect(openChildrenRows).toHaveBeenCalledTimes(1);
    expect(first.head).toEqual({ total: 2 });
    expect(first.items).toHaveLength(1);

    resolveStream();
    await vi.waitFor(() => expect(first.done).toBe(true));
  });

  it('流失败后重试按已收条数 offset 续拉并追加后续条目', async () => {
    const offsets: number[] = [];
    const openChildrenRows = vi.fn(
      async (
        _path: string,
        offset: number,
        handlers: { onHead?: (h: StreamHead) => void; onItem?: (item: TreeNode) => void },
      ) => {
        offsets.push(offset);
        if (offsets.length === 1) {
          handlers.onHead?.({ total: 2 });
          handlers.onItem?.({ path: 'a', kind: 'dir' });
          throw new Error('网络中断');
        }
        handlers.onHead?.({ total: 2 });
        handlers.onItem?.({ path: 'b', kind: 'md' });
      },
    );
    const ds = createDataStream({ api: makeApi({ openChildrenRows }) });

    const state = ds.ensureNodeStream('Halu');
    await vi.waitFor(() => expect(state.error).toBe('网络中断'));
    expect(state.items.map((x) => x.path)).toEqual(['a']);

    ds.retry(state.key);
    await vi.waitFor(() => expect(state.done).toBe(true));
    expect(offsets).toEqual([0, 1]);
    expect(state.items.map((x) => x.path)).toEqual(['a', 'b']);
  });

  it('waitForNodeItem 等到目标出现或流结束，不会把错误当命中', async () => {
    let itemHandler: ((item: TreeNode) => void) | undefined;
    const openChildrenRows = vi.fn(
      (
        _path: string,
        _offset: number,
        handlers: { onHead?: (h: StreamHead) => void; onItem?: (item: TreeNode) => void },
      ) => {
        itemHandler = handlers.onItem;
        return new Promise<void>(() => undefined);
      },
    );
    const ds = createDataStream({ api: makeApi({ openChildrenRows }) });

    const wait = ds.waitForNodeItem('', 'Halu/0004');
    itemHandler?.({ path: 'Halu', kind: 'dir' });
    itemHandler?.({ path: 'Halu/0004', kind: 'dir' });
    await expect(wait).resolves.toBe(true);
  });

  it('已结束但缺少目标的流返回 false', async () => {
    const openChildrenRows = vi.fn(
      async (
        _path: string,
        _offset: number,
        handlers: { onHead?: (h: StreamHead) => void },
      ) => {
        handlers.onHead?.({ total: 0 });
      },
    );
    const ds = createDataStream({ api: makeApi({ openChildrenRows }) });
    await expect(ds.waitForNodeItem('', 'missing')).resolves.toBe(false);
  });

  it('搜索流使用 search:<q> 缓存键并透传查询', async () => {
    const openSearchRows = vi.fn(
      async (
        _q: string,
        _offset: number,
        handlers: { onHead?: (h: StreamHead) => void; onItem?: (item: { path: string }) => void },
      ) => {
        handlers.onHead?.({ total: 1 });
        handlers.onItem?.({ path: 'a/1' });
      },
    );
    const ds = createDataStream({ api: makeApi({ openSearchRows }) });

    const state = ds.ensureSearchStream('赤旗');
    await vi.waitFor(() => expect(state.done).toBe(true));
    expect(state.key).toBe('search:赤旗');
    expect(openSearchRows).toHaveBeenCalledWith('赤旗', 0, expect.any(Object), undefined);
    expect(state.items.map((x) => x.path)).toEqual(['a/1']);
  });
});
