import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import type { Api } from '../../api/client';
import type { ContentTarget, TaskSchema } from '../../api/types';
import type { Transport } from '../../kernel/transport';
import { ServicesProvider } from '../../services/ServicesContext';
import { TaskForm } from './TaskForm';

function renderForm(
  api: Api,
  openTargetPicker: (opts: {
    initial: ContentTarget[];
    signal?: AbortSignal;
  }) => Promise<ContentTarget[] | null> = vi.fn(async () => null),
  onCreated: () => void = vi.fn(),
) {
  const view = render(
    <ServicesProvider
      services={{
        api,
        transport: {} as Transport,
        dataStream: {} as never,
        counts: {} as never,
      }}
    >
      <TaskForm openTargetPicker={openTargetPicker} onCreated={onCreated} />
    </ServicesProvider>,
  );
  return { ...view, openTargetPicker, onCreated };
}

const baseApi = (overrides: Partial<Api>): Api =>
  ({
    getTaskTypes: vi.fn(async () => [{ id: 'export', label: '导出', description: '导出为文件' }]),
    getTaskSchema: vi.fn(async (): Promise<TaskSchema> => ({
      description: '导出参数',
      fields: [
        { key: 'name', kind: 'text', label: '名称', required: true },
        { key: 'override', kind: 'boolean', label: '覆盖', default: true },
        { key: 'targets', kind: 'content_targets', label: '目标' },
      ],
    })),
    createTask: vi.fn(async () => ({ tasks: [{ kind: 'export', key: 'k1' }, { kind: 'export', key: 'k2' }] })),
    ...overrides,
  }) as unknown as Api;

describe('TaskForm', () => {
  it('加载类型与 schema，校验必填并提交创建任务', async () => {
    const api = baseApi({});
    const { container, onCreated } = renderForm(api);

    await waitFor(() => expect(container.querySelector('#tf-name')).toBeInTheDocument());
    expect(screen.getByText('导出参数')).toBeInTheDocument();
    expect((container.querySelector('#task-type-select') as HTMLSelectElement).value).toBe(
      'export',
    );

    fireEvent.click(container.querySelector('#task-submit')!);
    expect(container.querySelector('#task-form-msg')?.textContent).toBe('请填写：名称');
    expect(api.createTask).not.toHaveBeenCalled();

    fireEvent.change(container.querySelector('#tf-name')!, { target: { value: '我的书' } });
    fireEvent.click(container.querySelector('#task-submit')!);

    await waitFor(() =>
      expect(container.querySelector('#task-form-msg')?.textContent).toBe('已创建 2 个任务'),
    );
    expect(api.createTask).toHaveBeenCalledWith(
      'export',
      expect.objectContaining({ name: '我的书', override: true, targets: [] }),
      expect.any(Object),
    );
    expect(onCreated).toHaveBeenCalledTimes(1);
  });

  it('带 refresh 的字段变更会保留当前值重新加载 schema', async () => {
    const getTaskSchema = vi
      .fn<Api['getTaskSchema']>()
      .mockResolvedValueOnce({
        fields: [
          {
            key: 'format',
            kind: 'select',
            label: '格式',
            refresh: true,
            options: [
              { value: 'epub', label: 'EPUB' },
              { value: 'txt', label: 'TXT' },
            ],
          },
          { key: 'name', kind: 'text', label: '名称' },
        ],
      })
      .mockResolvedValueOnce({
        fields: [
          {
            key: 'format',
            kind: 'select',
            label: '格式',
            refresh: true,
            options: [
              { value: 'epub', label: 'EPUB' },
              { value: 'txt', label: 'TXT' },
            ],
          },
          { key: 'name', kind: 'text', label: '名称' },
          { key: 'encoding', kind: 'text', label: '编码', default: 'utf-8' },
        ],
      });
    const api = baseApi({ getTaskSchema });
    const { container } = renderForm(api);

    await waitFor(() =>
      expect(container.querySelector('#tf-format')).toBeInTheDocument(),
    );
    fireEvent.change(container.querySelector('#tf-name')!, { target: { value: '书名' } });
    fireEvent.change(container.querySelector('#tf-format')!, { target: { value: 'txt' } });

    await waitFor(() => expect(container.querySelector('#tf-encoding')).toBeInTheDocument());
    expect(getTaskSchema).toHaveBeenLastCalledWith(
      'export',
      expect.objectContaining({ format: 'txt', name: '书名' }),
      expect.any(Object),
    );
    expect((container.querySelector('#tf-format') as HTMLSelectElement).value).toBe('txt');
    expect((container.querySelector('#tf-name') as HTMLInputElement).value).toBe('书名');
  });

  it('内容目标选择器可回填与移除目标', async () => {
    const picker = vi.fn(async () => [{ path: 'Halu', kind: 'dir' as const }]);
    const api = baseApi({});
    const { container } = renderForm(api, picker);

    await waitFor(() =>
      expect(container.querySelector('[data-pick-targets="targets"]')).toBeInTheDocument(),
    );
    fireEvent.click(container.querySelector('[data-pick-targets="targets"]')!);
    await waitFor(() =>
      expect(container.querySelector('.tp-target-chips .pk-chip')?.textContent).toContain('Halu'),
    );
    expect(picker).toHaveBeenCalledWith(
      expect.objectContaining({ initial: [] }),
    );

    fireEvent.click(container.querySelector('[data-remove-target="0"]')!);
    expect(container.querySelector('.tp-target-chips')?.textContent).toBe('尚未选择目标');
  });
});
