import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, waitFor } from '@testing-library/react';
import type { Api } from '../../api/client';
import type { ContentTarget, StreamHead, TreeNode } from '../../api/types';
import type { Transport } from '../../kernel/transport';
import { ServicesProvider } from '../../services/ServicesContext';
import { ContentPicker } from './ContentPicker';

function makeApi(): Api {
  return {
    openChildrenRows: vi.fn(
      async (path: string, _offset: number, handlers: { onHead?: (h: StreamHead) => void; onItem?: (item: TreeNode) => void }) => {
        if (!path) {
          handlers.onHead?.({ total: 2, root: { title: '资料库' } });
          handlers.onItem?.({ path: 'Halu', kind: 'dir', name: 'Halu', title: '第一卷' });
          handlers.onItem?.({ path: 'Halu/0001', kind: 'md', name: '0001', title: '第一章' });
        } else if (path === 'Halu') {
          handlers.onHead?.({ total: 1 });
          handlers.onItem?.({ path: 'Halu/0002', kind: 'md', name: '0002', title: '第二章' });
        }
      },
    ),
  } as unknown as Api;
}

function renderPicker(api: Api, initial: ContentTarget[] = []) {
  const onClose = vi.fn();
  const view = render(
    <ServicesProvider
      services={{
        api,
        transport: {} as Transport,
        dataStream: {} as never,
        counts: {} as never,
      }}
    >
      <ContentPicker session={{ id: 1, initial }} onClose={onClose} />
    </ServicesProvider>,
  );
  return { ...view, onClose };
}

describe('ContentPicker', () => {
  it('加载根目录、展开子目录、勾选/移除目标并确认返回', async () => {
    const api = makeApi();
    const { container, onClose } = renderPicker(api, [{ path: 'Halu/0001', kind: 'md' }]);

    await waitFor(() => expect(container.querySelector('.pk-node[data-pk-path="Halu"]')).toBeInTheDocument());
    expect(container.querySelector('.pk-label')?.textContent).toBe('资料库');
    expect(container.querySelector('#picker-selected')?.textContent).toContain('Halu/0001');

    fireEvent.click(container.querySelector('[data-picker-toggle="Halu"]')!);
    await waitFor(() =>
      expect(container.querySelector('.pk-node[data-pk-path="Halu/0002"]')).toBeInTheDocument(),
    );

    const cb = container.querySelector(
      'input[data-picker-select][data-path="Halu/0002"]',
    ) as HTMLInputElement;
    fireEvent.click(cb);
    expect(container.querySelector('#picker-selected')?.textContent).toContain('第二章');

    fireEvent.click(container.querySelector('[data-picker-remove="0"]')!);
    expect(container.querySelector('#picker-selected')?.textContent).not.toContain('第一章');
    expect(container.querySelector('#picker-selected')?.textContent).toContain('第二章');
    expect(
      (container.querySelector('input[data-path="Halu/0001"]') as HTMLInputElement).checked,
    ).toBe(false);

    fireEvent.click(container.querySelector('#picker-ok')!);
    expect(onClose).toHaveBeenCalledWith([{ path: 'Halu/0002', kind: 'md' }]);
  });

  it('取消、清空与 Esc 关闭返回 null 或清空选择', async () => {
    const api = makeApi();
    const { container, onClose, unmount } = renderPicker(api, [
      { path: 'Halu/0001', kind: 'md' },
    ]);
    await waitFor(() => expect(container.querySelector('#picker-clear')).toBeInTheDocument());

    fireEvent.click(container.querySelector('#picker-clear')!);
    expect(container.querySelector('#picker-selected')?.textContent).toContain('未选择目标');
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(onClose).toHaveBeenLastCalledWith(null);
    fireEvent.click(container.querySelector('#picker-cancel')!);
    expect(onClose).toHaveBeenLastCalledWith(null);
    unmount();
  });

  it('session 信号中止时关闭选择器', async () => {
    const api = makeApi();
    const onClose = vi.fn();
    const ac = new AbortController();
    render(
      <ServicesProvider
        services={{ api, transport: {} as Transport, dataStream: {} as never, counts: {} as never }}
      >
        <ContentPicker session={{ id: 2, initial: [], signal: ac.signal }} onClose={onClose} />
      </ServicesProvider>,
    );
    ac.abort();
    await waitFor(() => expect(onClose).toHaveBeenCalledWith(null));
  });
});
