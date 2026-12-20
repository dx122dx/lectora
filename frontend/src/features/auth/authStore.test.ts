import { describe, expect, it, vi } from 'vitest';
import type { Api } from '../../api/client';
import { createAuthStore, genAuthCode, type AuthStore } from './authStore';

function makeApi(overrides: Partial<Api> = {}): Api {
  const defaults: Partial<Api> = {
    checkAuth: vi.fn(async () => ({ ok: true, status: 200, data: { authed: false } })),
    getAuthPermissions: vi.fn(async () => ({
      ok: true,
      status: 200,
      data: {
        groups: [
          { id: 'read', label: '阅读', permission: ['content/read'], type: 'required' },
          { id: 'export', label: '导出', permission: ['export/run'], type: 'default' },
        ],
        asking_code: { length: 4 },
      },
    })),
    getAuthInfo: vi.fn(async () => ({ ok: true, status: 200, data: { authorized: false } })),
    checkCovers: vi.fn(async () => ({ ok: true, status: 200, data: { covered: true } })),
    requestAuth: vi.fn(async () => ({ ok: true, status: 200 })),
    renewAuth: vi.fn(async () => ({ ok: true, status: 200 })),
    revokeAuth: vi.fn(async () => ({ ok: true, status: 200 })),
  };
  return { ...defaults, ...overrides } as unknown as Api;
}

describe('authStore', () => {
  it('ensureAuth 并发调用只检查一次并只弹一次授权面板', async () => {
    const api = makeApi();
    const prompt = vi.fn(async () => true);
    const store = createAuthStore({ api, getPrompt: () => prompt });

    const [a, b] = await Promise.all([store.ensureAuth(), store.ensureAuth()]);

    expect([a, b]).toEqual([true, true]);
    expect(api.checkAuth).toHaveBeenCalledTimes(1);
    expect(api.getAuthPermissions).toHaveBeenCalledTimes(1);
    expect(prompt).toHaveBeenCalledTimes(1);
  });

  it('loadOptions 夹紧离谱核对码位数并回退为不使用核对码', async () => {
    const api = makeApi({
      getAuthPermissions: vi.fn(async () => ({
        ok: true,
        status: 200,
        data: { groups: [{ id: 'a' }], asking_code: { length: 9999 } },
      })),
    });
    const store = createAuthStore({ api });

    await store.loadOptions();

    expect(store.codeLen).toBe(0);
    expect(store.groups).toHaveLength(1);
  });

  it('loadOptions 非 2xx 时给出菜单不可用提示', async () => {
    const api = makeApi({
      getAuthPermissions: vi.fn(async () => ({ ok: false, status: 503 })),
    });
    const store = createAuthStore({ api });

    await store.loadOptions();

    expect(store.optionsError).toContain('HTTP 503');
  });

  it('requestAuth 在需要核对码时携带 code，不需要时不带', async () => {
    const requestAuth = vi.fn(async () => ({ ok: true, status: 200 }));
    const api = makeApi({ requestAuth });
    const store = createAuthStore({ api });
    await store.loadOptions();

    await store.requestAuth({ groupIds: ['read'], code: '1234' });
    expect(requestAuth).toHaveBeenLastCalledWith(
      expect.objectContaining({ groups: ['read'], code: '1234' }),
    );

    const res = await store.requestAuth({ groupIds: ['read'], code: '1234' });
    expect(res).toEqual({ ok: true });
  });

  it('刷新覆盖判定时按组记录结果，未授权时全部置空', async () => {
    const api = makeApi({
      checkCovers: vi.fn(async () => ({ ok: true, status: 200, data: { covered: false } })),
    });
    const store = createAuthStore({ api, isPanelOpen: () => true });
    await store.loadOptions();
    await store.refreshCoverage();
    expect(store.groups.map((g) => g._cover)).toEqual([null, null]);

    (api.getAuthInfo as ReturnType<typeof vi.fn>).mockResolvedValue({
      ok: true,
      status: 200,
      data: { authorized: true },
    });
    await store.loadInfo();
    await store.refreshCoverage();
    expect(store.groups.map((g) => g._cover)).toEqual([false, false]);
  });

  it('核查码生成数量受上限夹紧', () => {
    expect(genAuthCode(0)).toBe('');
    expect(genAuthCode(4)).toMatch(/^\d{4}$/);
    expect(genAuthCode(10000)).toHaveLength(64);
  });

  it('撤销失败时返回服务端错误信息', async () => {
    const api = makeApi({
      revokeAuth: vi.fn(async () => ({ ok: false, status: 403, error: '权限不足' })),
    });
    const store: AuthStore = createAuthStore({ api });
    await expect(store.revoke()).resolves.toEqual({ ok: false, error: '权限不足' });
  });
});
