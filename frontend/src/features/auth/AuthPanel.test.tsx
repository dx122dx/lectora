import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import type { Api } from '../../api/client';
import type { Transport } from '../../kernel/transport';
import type { CountsStore } from '../reader/counts';
import type { DataStream } from '../reader/dataStream';
import { ServicesProvider } from '../../services/ServicesContext';
import { OverlayProvider, useOverlay } from '../overlay/OverlayContext';
import { AuthProvider } from './AuthContext';
import { AuthPanel } from './AuthPanel';
import { createAuthStore } from './authStore';

function AuthTrigger() {
  const { togglePanel } = useOverlay();
  return (
    <button id="btn-auth" type="button" onClick={() => togglePanel('auth')}>
      授权
    </button>
  );
}

function makeApi(overrides: Partial<Api> = {}): Api {
  const base: Partial<Api> = {
    checkAuth: vi.fn(async () => ({ ok: true, status: 200, data: { authed: true } })),
    getAuthInfo: vi.fn(async () => ({
      ok: true,
      status: 200,
      data: {
        authorized: true,
        kind: 'admin',
        name: 'browser',
        permissions: ['content/read'],
        issued_at: 1_700_000_000,
        expires_at: 1_700_003_600,
        renew: { allowed: true, max_duration: 3600, max_expires_at: 1_700_259_200 },
      },
    })),
    getAuthPermissions: vi.fn(async () => ({
      ok: true,
      status: 200,
      data: {
        groups: [
          { id: 'read', label: '阅读', type: 'required', permission: ['content/read'] },
          { id: 'export', label: '导出', type: 'default', permission: ['export/run'] },
        ],
        asking_code: { length: 4 },
      },
    })),
    checkCovers: vi.fn(async () => ({ ok: true, status: 200, data: { covered: true } })),
    renewAuth: vi.fn(async () => ({ ok: true, status: 200 })),
    revokeAuth: vi.fn(async () => ({ ok: true, status: 200 })),
    requestAuth: vi.fn(async () => ({ ok: false, status: 403, error: '用户拒绝授权' })),
  };
  return { ...base, ...overrides } as unknown as Api;
}

function renderPanel(api: Api) {
  const store = createAuthStore({
    api,
    isPanelOpen: () =>
      Boolean(document.getElementById('auth-panel')?.classList.contains('show')),
  });
  return render(
    <ServicesProvider
      services={{
        api,
        transport: {} as Transport,
        dataStream: {} as DataStream,
        counts: {} as CountsStore,
      }}
    >
      <OverlayProvider>
        <AuthProvider store={store}>
          <AuthTrigger />
          <AuthPanel />
        </AuthProvider>
      </OverlayProvider>
    </ServicesProvider>,
  );
}

describe('AuthPanel', () => {
  it('打开面板后初始化权限组、核对码掩码与授权摘要', async () => {
    const api = makeApi();
    renderPanel(api);

    fireEvent.click(screen.getByText('授权'));
    await waitFor(() => expect(document.getElementById('auth-panel')).toHaveClass('show'));

    expect(screen.getByText('已授权')).toBeInTheDocument();
    await waitFor(() => expect(document.querySelector('input[data-group="read"]')).toBeInTheDocument());
    expect(document.getElementById('auth-code')?.textContent).toBe('····');
    const read = document.querySelector('input[data-group="read"]') as HTMLInputElement;
    const exp = document.querySelector('input[data-group="export"]') as HTMLInputElement;
    expect(read.checked).toBe(true);
    expect(read.disabled).toBe(true);
    expect(exp.checked).toBe(true);
    await waitFor(() => expect(document.querySelectorAll('.cov.ok')).toHaveLength(2));
  });

  it('提交申请时请求失败会展示错误并恢复按钮可用', async () => {
    const requestAuth = vi.fn(async () => ({ ok: false, status: 403, error: '用户拒绝授权' }));
    const api = makeApi({ requestAuth });
    renderPanel(api);

    fireEvent.click(screen.getByText('授权'));
    await waitFor(() =>
      expect(document.querySelector('input[data-group="export"]')).toBeInTheDocument(),
    );
    await waitFor(() =>
      expect(document.getElementById('auth-code-row')?.style.display).not.toBe('none'),
    );

    fireEvent.click(screen.getByText('申请授权'));

    await waitFor(() => expect(document.getElementById('auth-msg')?.textContent).toBe('用户拒绝授权'));
    expect(requestAuth).toHaveBeenCalledWith(
      expect.objectContaining({ groups: expect.arrayContaining(['read', 'export']) }),
    );
    expect(screen.getByText('申请授权')).toBeEnabled();
    expect(document.getElementById('auth-code')?.textContent).not.toContain('·');
  });

  it('未授权时禁用撤销与续期，并隐藏自动续期按钮能力', async () => {
    const api = makeApi({
      getAuthInfo: vi.fn(async () => ({
        ok: true,
        status: 200,
        data: { authorized: false },
      })),
    });
    renderPanel(api);

    fireEvent.click(screen.getByText('授权'));
    await waitFor(() => expect(screen.getByText('未授权')).toBeInTheDocument());
    expect(screen.getByText('撤销授权')).toBeDisabled();
    expect(screen.getByText('立即续期')).toBeDisabled();
  });
});
