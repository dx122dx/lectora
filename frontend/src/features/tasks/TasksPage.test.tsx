import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import type { Api } from '../../api/client';
import type { Transport } from '../../kernel/transport';
import { ServicesProvider } from '../../services/ServicesContext';
import { TasksPage } from './TasksPage';

function makeApi(overrides: Partial<Api> = {}): Api {
  const base: Partial<Api> = {
    listTasks: vi.fn(async () => [
      {
        id: '1',
        kind: 'export',
        key: 'k1',
        title: '导出任务',
        state: 'running',
        done: 1,
        total: 2,
        elapsed: 10,
        files: { 'a.txt': 'x' },
      },
      { id: '2', kind: 'source', key: 'k2', title: '更新源', state: 'done', elapsed: 5 },
    ]),
    getTask: vi.fn(async () => ({
      id: '1',
      kind: 'export',
      key: 'k1',
      title: '导出任务',
      state: 'running',
      done: 1,
      total: 2,
      elapsed: 12,
      phase: '渲染',
      current: '第 1 章',
      stages: [
        { depth: 1, phase: 'progress', title: '分包下载', done: 1, total: 4, current: 'part1.txt' },
      ],
      logs: ['line1', 'line2'],
      files: { 'a.txt': 'x' },
    })),
    getTaskTypes: vi.fn(async () => []),
    getTaskSchema: vi.fn(async () => ({ fields: [] })),
    createTask: vi.fn(async () => ({})),
    cancelTask: vi.fn(async () => ({})),
    deleteTask: vi.fn(async () => ({})),
  };
  return { ...base, ...overrides } as unknown as Api;
}

function renderPage(api: Api) {
  return render(
    <MemoryRouter>
      <ServicesProvider
        services={{ api, transport: {} as Transport, dataStream: {} as never, counts: {} as never }}
      >
        <TasksPage />
      </ServicesProvider>
    </MemoryRouter>,
  );
}

describe('TasksPage', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    document.body.dataset.page = '';
  });

  it('加载任务列表、汇总、筛选与详情展开', async () => {
    const api = makeApi();
    const { container } = renderPage(api);

    await waitFor(() =>
      expect(container.querySelector('#tasks-summary')?.textContent).toBe(
        '进行中 1 · 全部 2',
      ),
    );
    expect(container.querySelectorAll('.task-row')).toHaveLength(2);
    expect(document.body.dataset.page).toBe('tasks');

    fireEvent.change(container.querySelector('#task-search')!, { target: { value: '导出' } });
    expect(container.querySelectorAll('.task-row')).toHaveLength(1);

    fireEvent.change(container.querySelector('#task-search')!, { target: { value: '' } });
    fireEvent.change(container.querySelector('#task-state-filter')!, { target: { value: 'done' } });
    expect(container.querySelectorAll('.task-row')).toHaveLength(1);
    expect(container.querySelector('.task-title')?.textContent).toBe('更新源');

    fireEvent.change(container.querySelector('#task-state-filter')!, { target: { value: '' } });
    const runningToggle = container.querySelector(
      '.task-row[data-kind="export"] [data-action="toggle"]',
    )!;
    fireEvent.click(runningToggle);
    await waitFor(() => expect(api.getTask).toHaveBeenCalledWith('export', 'k1', expect.any(Object)));
    await waitFor(() =>
      expect(container.querySelector('.task-logs')?.textContent).toContain('line1'),
    );
    expect(container.querySelector('.task-logs')?.textContent).toContain('line2');
    expect(container.querySelector('.task-detail')?.textContent).toContain('当前：第 1 章');
    expect(container.querySelector('.task-detail-grid')?.textContent).not.toContain('阶段');
    expect(container.querySelector('.task-progress-label')?.textContent).toBe('渲染');
    expect(container.querySelector('.task-stage-row')?.textContent).toContain('分包下载');
    expect(container.querySelector('.task-stage-row')?.textContent).toContain('1/4');
  });

  it('取消与删除任务调用对应接口并刷新列表', async () => {
    const confirmSpy = vi.spyOn(window, 'confirm').mockReturnValue(true);
    const api = makeApi();
    const { container } = renderPage(api);

    await waitFor(() => expect(container.querySelectorAll('.task-row')).toHaveLength(2));

    fireEvent.click(
      container.querySelector('.task-row[data-kind="export"] [data-action="cancel"]')!,
    );
    await waitFor(() => expect(api.cancelTask).toHaveBeenCalledWith('export', 'k1', expect.any(Object)));

    fireEvent.click(
      container.querySelector('.task-row[data-kind="source"] [data-action="delete"]')!,
    );
    await waitFor(() => expect(api.deleteTask).toHaveBeenCalledWith('source', 'k2', expect.any(Object)));
    expect(confirmSpy).toHaveBeenCalledWith(expect.stringContaining('删除任务「数据源更新 k2」'));
  });

  it('点击刷新按钮重新拉取任务列表', async () => {
    const api = makeApi();
    const { container } = renderPage(api);
    await waitFor(() => expect(api.listTasks).toHaveBeenCalledTimes(1));
    fireEvent.click(container.querySelector('#btn-task-refresh')!);
    await waitFor(() => expect(api.listTasks).toHaveBeenCalledTimes(2));
  });

  it('任务类型加载为空时展示空状态', async () => {
    const api = makeApi();
    const { container } = renderPage(api);
    await waitFor(() =>
      expect(container.querySelector('#task-form')?.textContent).toContain('暂无可用的任务类型'),
    );
    expect(container.querySelector('#task-type-select')?.textContent).toContain('暂无可用任务类型');
  });
});
