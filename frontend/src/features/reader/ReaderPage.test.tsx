import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, waitFor } from '@testing-library/react';
import type { Api } from '../../api/client';
import type { ChapterFetchResult, SearchHit, StreamHead, TreeNode } from '../../api/types';
import type { Transport } from '../../kernel/transport';
import { ServicesProvider } from '../../services/ServicesContext';
import { AppearanceProvider } from '../appearance/AppearanceContext';
import { createCounts } from './counts';
import { createDataStream } from './dataStream';
import { ReaderPage } from './ReaderPage';

interface RowHandlers<T> {
  onHead?: (h: StreamHead) => void;
  onItem?: (item: T) => void;
}

function renderReader(api: Api) {
  const dataStream = createDataStream({ api });
  const counts = createCounts({ api });
  return render(
    <ServicesProvider
      services={{ api, transport: {} as Transport, dataStream, counts }}
    >
      <AppearanceProvider>
        <ReaderPage />
      </AppearanceProvider>
    </ServicesProvider>,
  );
}

function chapterResult(chapter: Record<string, unknown>): ChapterFetchResult {
  return { ok: true, status: 200, chapter: chapter as never };
}

describe('ReaderPage', () => {
  beforeEach(() => {
    document.body.className = '';
    document.body.dataset.page = '';
    localStorage.clear();
  });

  it('加载目录树、展开目录页、打开章节、图片兜底与上下章导航', async () => {
    const openChildrenRows = vi.fn(
      async (
        path: string,
        _offset: number,
        handlers: RowHandlers<TreeNode>,
      ) => {
        if (!path) {
          handlers.onHead?.({ total: 2, root: { title: '临高启明' } });
          handlers.onItem?.({ path: 'Halu', kind: 'dir', name: 'Halu', title: '第一卷', n: 1 });
          handlers.onItem?.({ path: 'Halu/0001', kind: 'md', name: '0001', title: '第一章' });
        } else if (path === 'Halu') {
          handlers.onHead?.({ total: 1 });
          handlers.onItem?.({ path: 'Halu/0002', kind: 'md', name: '0002', title: '第二章' });
        }
      },
    );
    const getChapter = vi.fn(async (path: string): Promise<ChapterFetchResult> => {
      if (path === 'Halu') {
        return chapterResult({
          is_dir: true,
          title: '第一卷',
          name: 'Halu',
          description: '卷一简介',
          chain: [{ name: 'Halu', title: '第一卷' }],
          html: '<p>卷正文</p>',
        });
      }
      if (path === 'Halu/0002') {
        return chapterResult({
          title: '第二章',
          name: '0002',
          author: '作者',
          index: 2,
          total: 2,
          chain: [{ name: 'Halu', title: '第一卷' }, { name: '0002', title: '第二章' }],
          html: '<p>第二章正文</p>',
          prev: 'Halu/0001',
          next: null,
        });
      }
      return chapterResult({
        title: '第一章',
        name: '0001',
        author: '作者',
        index: 1,
        total: 2,
        chain: [{ name: 'Halu', title: '第一卷' }, { name: '0001', title: '第一章' }],
        html: '<p>第一章正文</p><img src="/img.png">',
        prev: null,
        next: 'Halu/0002',
      });
    });
    const api = {
      openChildrenRows,
      getChapter,
      getPlaceholder: vi.fn(async () => ({ state: 'done' })),
    } as unknown as Api;

    const { container } = renderReader(api);

    await waitFor(() =>
      expect(container.querySelector('#tree .tnode[data-path="Halu"]')).toBeInTheDocument(),
    );
    expect(container.querySelector('#tree .tlabel')?.textContent).toBe('临高启明');

    fireEvent.click(container.querySelector('#tree .tnode[data-path="Halu"] .tnode-row')!);
    await waitFor(() => expect(container.querySelector('#reader h1')?.textContent).toBe('第一卷'));
    expect(openChildrenRows).toHaveBeenCalledWith('Halu', 0, expect.any(Object), undefined);
    await waitFor(() =>
      expect(container.querySelector('.dir-item[data-path="Halu/0002"]')).toBeInTheDocument(),
    );

    fireEvent.click(container.querySelector('#tree .tnode[data-path="Halu/0001"] .tnode-row')!);
    await waitFor(() => expect(container.querySelector('#reader h1')?.textContent).toBe('第一章'));
    expect(container.querySelector('.ch-body')?.textContent).toContain('第一章正文');
    const img = container.querySelector('.ch-body img')!;
    fireEvent.error(img);
    expect(container.querySelector('.ch-body .img-missing')?.textContent).toContain('图片加载失败');

    const next = container.querySelector('a.nav-btn[data-nav="Halu/0002"]') as HTMLAnchorElement;
    fireEvent.click(next);
    await waitFor(() => expect(container.querySelector('#reader h1')?.textContent).toBe('第二章'));
    expect(container.querySelector('a.nav-btn[data-nav="Halu/0001"]')).toBeInTheDocument();
  });

  it('搜索回车加载结果并点击结果打开章节', async () => {
    const openChildrenRows = vi.fn(async () => undefined);
    const openSearchRows = vi.fn(
      async (_q: string, _offset: number, handlers: RowHandlers<SearchHit>) => {
        handlers.onHead?.({ total: 1 });
        handlers.onItem?.({
          path: 'Halu/0001',
          kind: 'md',
          title: '第一章',
          chain: [
            { name: 'Halu', title: '第一卷' },
            { name: '0001', title: '第一章' },
          ],
        });
      },
    );
    const getChapter = vi.fn(async () =>
      chapterResult({ title: '第一章', name: '0001', index: 1, total: 1, html: '<p>正文</p>' }),
    );
    const api = {
      openChildrenRows,
      openSearchRows,
      getChapter,
      getPlaceholder: vi.fn(async () => ({ state: 'done' })),
    } as unknown as Api;
    const { container } = renderReader(api);

    const input = container.querySelector('#search-input') as HTMLInputElement;
    fireEvent.change(input, { target: { value: '赤旗' } });
    fireEvent.keyDown(input, { key: 'Enter' });

    await waitFor(() =>
      expect(container.querySelector('#search-total')?.textContent).toBe('共 1 条结果'),
    );
    expect(openSearchRows).toHaveBeenCalledWith('赤旗', 0, expect.any(Object), undefined);
    expect(container.querySelector('.di-crumb')?.textContent).toBe('第一卷');
    expect(container.querySelector('.di-title')?.textContent).toBe('第一章');
    fireEvent.click(container.querySelector('.dir-item[data-path="Halu/0001"]')!);
    await waitFor(() => expect(container.querySelector('#reader h1')?.textContent).toBe('第一章'));
  });

  it('延迟加载失败显示横幅并可点击重试', async () => {
    let attempts = 0;
    const openChildrenRows = vi.fn(
      async (_path: string, _offset: number, handlers: RowHandlers<TreeNode>) => {
        handlers.onHead?.({ total: 1 });
        handlers.onItem?.({ path: 'Halu/0001', kind: 'md', title: '第一章' });
      },
    );
    const getChapter = vi.fn(async () => {
      attempts += 1;
      return chapterResult({
        title: '第一章',
        name: '0001',
        index: 1,
        total: 1,
        html: '<p>正文</p>',
      });
    });
    const getPlaceholder = vi.fn(async () => ({
      state: 'error',
      message: '解析失败',
    }));
    const api = {
      openChildrenRows,
      getChapter,
      getPlaceholder,
    } as unknown as Api;
    const { container } = renderReader(api);

    await waitFor(() =>
      expect(container.querySelector('#tree .tnode[data-path="Halu/0001"]')).toBeInTheDocument(),
    );
    fireEvent.click(container.querySelector('#tree .tnode[data-path="Halu/0001"] .tnode-row')!);

    await waitFor(() =>
      expect(container.querySelector('.load-error-banner')?.textContent).toContain('解析失败'),
    );
    expect(attempts).toBe(1);
    fireEvent.click(container.querySelector('#btn-retry-load')!);
    await waitFor(() => expect(attempts).toBe(2));
  });
});
