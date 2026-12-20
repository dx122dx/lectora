// SPDX-License-Identifier: AGPL-3.0-only
// SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
/* 授权状态、申请/续期/撤销、摘要、覆盖判定与状态看门狗（不含面板 DOM）。 */

import type { Api } from '../../api/client';
import type { AuthGroup, AuthInfo } from '../../api/types';

export const AUTH_RENEW_MS = 10 * 60 * 1000;
export const AUTH_WATCH_MS = 15_000;

const AUTH_CODE_MAX = 64;

function messageOf(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
}

function randomClientId(): string {
  try {
    const a = new Uint8Array(8);
    if (window.crypto?.getRandomValues) window.crypto.getRandomValues(a);
    else for (let i = 0; i < a.length; i += 1) a[i] = Math.floor(Math.random() * 256);
    return [...a].map((b) => b.toString(16).padStart(2, '0')).join('');
  } catch {
    return 'c' + Math.random().toString(16).slice(2);
  }
}

const CLIENT_ID = randomClientId();

/* 位数上限：服务端给的值一律先夹紧再用，避免 new Uint8Array(n) 因离谱值抛 RangeError。 */
export function genAuthCode(n: number): string {
  const count = Math.max(0, Math.min(AUTH_CODE_MAX, Math.trunc(Number(n)) || 0));
  if (!count) return '';
  const a = new Uint8Array(count);
  try {
    if (window.crypto?.getRandomValues) window.crypto.getRandomValues(a);
    else for (let i = 0; i < count; i += 1) a[i] = Math.floor(Math.random() * 256);
  } catch {
    for (let i = 0; i < count; i += 1) a[i] = Math.floor(Math.random() * 256);
  }
  let s = '';
  for (let i = 0; i < count; i += 1) s += String(a[i]! % 10);
  return s;
}

export type AuthEvent = 'options' | 'info' | 'coverage';
export type AuthPrompt = () => Promise<boolean>;

export interface AuthStoreDeps {
  api: Api;
  isPanelOpen?: () => boolean;
  getPrompt?: () => AuthPrompt | null;
}

export interface AuthActionResult {
  ok: boolean;
  error?: string;
}

export interface AuthStore {
  subscribe(fn: (kind: AuthEvent) => void): () => void;
  getVersion(): number;
  check(): Promise<boolean>;
  loadOptions(): Promise<void>;
  loadOptionsRetry(tries: number): Promise<void>;
  ensureAuth(): Promise<boolean>;
  loadInfo(): Promise<AuthInfo>;
  renew(): Promise<boolean>;
  watch(): Promise<void>;
  refreshCoverage(): Promise<void>;
  requestAuth(opts: { groupIds: string[]; code: string }): Promise<AuthActionResult>;
  revoke(): Promise<AuthActionResult>;
  setPrompt(prompt: AuthPrompt | null): void;
  genCode(n?: number): string;
  readonly groups: AuthGroup[];
  readonly optionsError: string;
  readonly codeLen: number;
  readonly info: AuthInfo;
}

export function createAuthStore({
  api,
  isPanelOpen = () => false,
  getPrompt = () => null,
}: AuthStoreDeps): AuthStore {
  let groups: AuthGroup[] = [];
  let optionsError = '';
  let codeLen = 6;
  let info: AuthInfo = { authorized: false };
  let last: boolean | null = null;
  let authPromise: Promise<boolean> | null = null;
  let covSeq = 0;
  let version = 0;
  let promptOverride: AuthPrompt | null = null;
  const subs = new Set<(kind: AuthEvent) => void>();

  function emit(kind: AuthEvent) {
    version += 1;
    for (const fn of [...subs]) {
      try {
        fn(kind);
      } catch {
        // 单个订阅者失败不影响其他订阅者。
      }
    }
  }

  async function check(): Promise<boolean> {
    try {
      const res = await api.checkAuth();
      return res.ok && Boolean(res.data?.authed);
    } catch {
      return false;
    }
  }

  async function loadOptions(): Promise<void> {
    try {
      const res = await api.getAuthPermissions();
      if (!res.ok) {
        optionsError = `权限组菜单不可用（HTTP ${res.status}）——请确认服务端已启动`;
        console.warn('loadAuthOptions:', optionsError);
        emit('options');
        return;
      }
      const d = res.data ?? {};
      if (Array.isArray(d.groups)) groups = d.groups;
      const ac = d.asking_code ?? {};
      if (typeof ac.length === 'number' && Number.isFinite(ac.length)) {
        const n = Math.trunc(ac.length);
        if (n >= 0 && n <= AUTH_CODE_MAX) codeLen = n;
        else {
          codeLen = 0;
          console.warn('[reader] 服务端核对码位数不合理，已按不使用处理：', ac.length);
        }
      }
      optionsError = groups.length
        ? ''
        : '服务端未配置权限组（config.json → server.auth.groups）';
    } catch (e) {
      optionsError = '权限组菜单请求失败：' + messageOf(e);
      console.warn('loadAuthOptions:', optionsError);
    }
    emit('options');
  }

  async function loadOptionsRetry(tries: number): Promise<void> {
    await loadOptions();
    if (groups.length || tries <= 1) return;
    await new Promise((resolve) => setTimeout(resolve, 500));
    await loadOptionsRetry(tries - 1);
  }

  async function ensureOnce(): Promise<boolean> {
    try {
      if (await check()) return true;
      await loadOptions();
      const prompt = promptOverride ?? getPrompt();
      return prompt ? await prompt() : false;
    } finally {
      authPromise = null;
    }
  }

  function ensureAuth(): Promise<boolean> {
    if (!authPromise) authPromise = ensureOnce();
    return authPromise;
  }

  async function loadInfo(): Promise<AuthInfo> {
    try {
      const res = await api.getAuthInfo();
      info = res.ok && res.data ? res.data : { authorized: false };
    } catch {
      info = { authorized: false };
    }
    emit('info');
    return info;
  }

  async function renew(): Promise<boolean> {
    try {
      const res = await api.renewAuth();
      if (!res.ok) return false;
      last = true;
      if (isPanelOpen()) await loadInfo();
      return true;
    } catch {
      return false;
    }
  }

  async function watch(): Promise<void> {
    if (document.hidden) return;
    const now = await check();
    if (isPanelOpen()) await loadInfo();
    if (last === null) {
      last = now;
      return;
    }
    if (now === last) return;
    last = now;
    if (now) {
      location.reload();
    } else {
      authPromise = null;
      void ensureAuth();
    }
  }

  async function refreshCoverage(): Promise<void> {
    if (!isPanelOpen()) return;
    const seq = ++covSeq;
    if (!info.authorized) {
      groups.forEach((g) => {
        g._cover = null;
      });
      emit('coverage');
      return;
    }
    await Promise.all(
      groups.map(async (g) => {
        let st: boolean | null = null;
        try {
          const res = await api.checkCovers(g.permission ?? []);
          if (res.ok) st = Boolean(res.data?.covered);
          else console.warn('[reader] covers 判定失败：', g.id, res.status);
        } catch (e) {
          console.warn('[reader] covers 请求失败：', g.id, e);
        }
        if (seq !== covSeq) return;
        g._cover = st;
        emit('coverage');
      }),
    );
  }

  async function requestAuth({ groupIds, code }: { groupIds: string[]; code: string }): Promise<AuthActionResult> {
    const payload: { groups: string[]; client_id: string; code?: string } = {
      groups: groupIds,
      client_id: CLIENT_ID,
    };
    if (codeLen > 0) payload.code = code;
    try {
      const res = await api.requestAuth(payload);
      if (res.ok) return { ok: true };
      return { ok: false, error: res.error ?? `HTTP ${res.status}` };
    } catch (e) {
      return { ok: false, error: '请求失败：' + messageOf(e) };
    }
  }

  async function revoke(): Promise<AuthActionResult> {
    try {
      const res = await api.revokeAuth();
      if (!res.ok) return { ok: false, error: res.error ?? `HTTP ${res.status}` };
      last = false;
      return { ok: true };
    } catch (e) {
      return { ok: false, error: '撤销失败：' + messageOf(e) };
    }
  }

  return {
    subscribe(fn) {
      subs.add(fn);
      return () => {
        subs.delete(fn);
      };
    },
    getVersion() {
      return version;
    },
    check,
    loadOptions,
    loadOptionsRetry,
    ensureAuth,
    loadInfo,
    renew,
    watch,
    refreshCoverage,
    requestAuth,
    revoke,
    setPrompt(prompt: AuthPrompt | null) {
      promptOverride = prompt;
    },
    genCode(n?: number) {
      return genAuthCode(n === undefined ? codeLen : n);
    },
    get groups() {
      return groups;
    },
    get optionsError() {
      return optionsError;
    },
    get codeLen() {
      return codeLen;
    },
    get info() {
      return info;
    },
  };
}
