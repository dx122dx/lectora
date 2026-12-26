// SPDX-License-Identifier: AGPL-3.0-only
// SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';

const api = {
  checkAuth: vi.fn(async () => ({ ok: true, status: 200, data: { authed: true } })),
  getAuthInfo: vi.fn(async () => ({
    ok: true,
    status: 200,
    data: {
      authorized: true,
      kind: 'persistent',
      name: 'demo',
      permissions: ['get://content/**'],
      issued_at: 0,
      expires_at: 0,
      renew: { allowed: false, max_duration: 0, max_expires_at: 0 },
    },
  })),
  getAuthPermissions: vi.fn(async () => ({
    ok: true,
    status: 200,
    data: { groups: [], asking_code: { length: 6 } },
  })),
  renewAuth: vi.fn(async () => ({ ok: true, status: 200, data: { renewed: true } })),
  requestAuth: vi.fn(async () => ({ ok: true, status: 200, data: {} })),
  revokeAuth: vi.fn(async () => ({ ok: true, status: 200, data: {} })),
  checkCovers: vi.fn(async () => ({ ok: true, status: 200, data: { covered: true } })),
  getUi: vi.fn(async () => ({ shell: '/app/lectora.webview/shell/', pages: [] })),
  invokeUri: vi.fn(async () => undefined),
};

vi.mock('../../api/client', () => ({
  createApi: () => api,
}));

import ShellApp from './ShellApp';

describe('ShellApp', () => {
  beforeEach(() => {
    localStorage.clear();
    document.documentElement.removeAttribute('data-theme');
    document.documentElement.removeAttribute('style');
    document.body.className = '';
  });

  it('授权面板关闭后可重新打开，且全局外观可从 shell 切换主题', async () => {
    render(<ShellApp />);

    const authBtn = document.getElementById('btn-auth')!;
    await waitFor(() => expect(authBtn.textContent).toContain('已授权'));
    const panel = document.getElementById('auth-panel')!;

    fireEvent.click(authBtn);
    await waitFor(() => expect(panel).toHaveClass('show'));

    fireEvent.click(document.getElementById('shell-main')!);
    await waitFor(() => expect(panel).not.toHaveClass('show'));

    fireEvent.click(authBtn);
    await waitFor(() => expect(panel).toHaveClass('show'));

    fireEvent.click(document.getElementById('btn-appear')!);
    await waitFor(() =>
      expect(document.getElementById('appear-panel')).toHaveClass('show'),
    );
    fireEvent.click(screen.getByTitle('暗黑'));
    expect(document.documentElement).toHaveAttribute('data-theme', 'dark');
    expect(document.getElementById('shell-panels')).toBeNull();
    expect(document.getElementById('btn-appear')).not.toBeNull();
  });
});
