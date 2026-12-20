// SPDX-License-Identifier: AGPL-3.0-only
// SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render } from '@testing-library/react';
import App from './App';

vi.mock('./features/reader/ReaderPage', () => ({ ReaderPage: () => null }));
vi.mock('./features/tasks/TasksPage', () => ({ TasksPage: () => null }));

describe('右侧快捷栏', () => {
  beforeEach(() => {
    window.location.hash = '';
    localStorage.clear();
  });

  it('切换页面后更新对应按钮高亮', () => {
    const { container } = render(<App />);
    expect(container.querySelector('#rail')).not.toBeNull();
    expect(container.querySelector('#btn-reader')?.classList.contains('on')).toBe(true);

    fireEvent.click(container.querySelector('#btn-tasks')!);
    expect(container.querySelector('#btn-tasks')?.classList.contains('on')).toBe(true);
    expect(container.querySelector('#btn-reader')?.classList.contains('on')).toBe(false);
  });

  it('Aa 按钮打开阅读设置面板', () => {
    const { container } = render(<App />);
    fireEvent.click(container.querySelector('#btn-appear')!);
    expect(container.querySelector('#appear-panel')?.classList.contains('show')).toBe(true);
  });

  it('授权按钮打开授权面板', () => {
    const { container } = render(<App />);
    fireEvent.click(container.querySelector('#btn-auth')!);
    expect(container.querySelector('#auth-panel')?.classList.contains('show')).toBe(true);
  });
});
