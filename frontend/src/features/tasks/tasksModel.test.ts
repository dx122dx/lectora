import { describe, expect, it } from 'vitest';
import type { TaskInfo } from '../../api/types';
import {
  filteredTasks,
  fmtBytes,
  fmtElapsed,
  fmtEta,
  fmtProgress,
  idOf,
  kindLabel,
  kindOptions,
  stateLabel,
  summaryText,
  taskTitle,
} from './tasksModel';

const tasks: TaskInfo[] = [
  { id: '1', kind: 'export', key: 'k1', title: '导出 EPUB', state: 'running', elapsed: 65 },
  { id: '2', kind: 'source', key: 'k2', state: 'error', elapsed: 3661 },
  { id: '3', kind: 'custom', key: 'k3', state: 'done', elapsed: 12 },
];

describe('tasksModel', () => {
  it('文案与耗时格式化', () => {
    expect(stateLabel('running')).toBe('进行中');
    expect(stateLabel('weird')).toBe('weird');
    expect(kindLabel('export')).toBe('导出');
    expect(kindLabel('custom')).toBe('custom');
    expect(taskTitle(tasks[0]!)).toBe('导出 EPUB');
    expect(taskTitle(tasks[1]!)).toBe('source:k2');
    expect(fmtElapsed(59)).toBe('59s');
    expect(fmtElapsed(65)).toBe('1m05s');
    expect(fmtElapsed(3661)).toBe('1h01m');
    expect(idOf({ kind: 'a', key: 'b' })).toBe('a\0b');
  });

  it('按进度类型格式化字节、项目与 ETA', () => {
    expect(fmtBytes(512)).toBe('512 B');
    expect(fmtBytes(1536)).toBe('1.5 kB');
    expect(fmtBytes(4194304)).toBe('4.0 MB');
    expect(fmtBytes(2 * 1024 ** 3)).toBe('2.00 GB');
    expect(fmtProgress(1536, 4194304, 'bytes')).toBe('1.5 kB / 4.0 MB');
    expect(fmtProgress(1536, 0, 'bytes')).toBe('1.5 kB');
    expect(fmtProgress(1, 4, 'count')).toBe('1 / 4 项');
    expect(fmtProgress(3, 0)).toBe('3 项');
    expect(fmtEta(null)).toBe('');
    expect(fmtEta(undefined)).toBe('');
    expect(fmtEta(0)).toBe('0:00:00');
    expect(fmtEta(3661.9)).toBe('1:01:01');
  });

  it('按类型、状态与全文关键词筛选', () => {
    expect(filteredTasks(tasks, { q: '', kind: 'export', state: '' })).toHaveLength(1);
    expect(filteredTasks(tasks, { q: '', kind: '', state: 'error' })).toHaveLength(1);
    expect(filteredTasks(tasks, { q: '导出', kind: '', state: '' })).toHaveLength(1);
    expect(filteredTasks(tasks, { q: '自定义', kind: '', state: '' })).toHaveLength(0);
    expect(filteredTasks(tasks, { q: '', kind: '', state: '' })).toHaveLength(3);
  });

  it('类型选项按固定顺序并保留当前筛选值', () => {
    expect(kindOptions(tasks, '')).toEqual(['export', 'source', 'custom']);
    expect(kindOptions(tasks, 'extra')).toEqual(['export', 'source', 'custom', 'extra']);
  });

  it('汇总进行中与失败数量', () => {
    expect(summaryText(tasks)).toBe('进行中 1 · 全部 3 · 失败 1');
    expect(summaryText([])).toBe('进行中 0 · 全部 0');
  });
});
