// SPDX-License-Identifier: AGPL-3.0-only
// SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
/* 授权 Provider：唯一注册续期与看门狗定时器，集中管理授权状态。 */

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from 'react';
import {
  AUTH_RENEW_MS,
  AUTH_WATCH_MS,
  type AuthPrompt,
  type AuthStore,
} from './authStore';

export interface AuthContextValue {
  store: AuthStore;
  version: number;
  setPromptHandler: (fn: AuthPrompt | null) => void;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({
  store,
  children,
}: {
  store: AuthStore;
  children: ReactNode;
}) {
  const [version, setVersion] = useState(0);

  useEffect(
    () =>
      store.subscribe(() => {
        setVersion((v) => v + 1);
      }),
    [store],
  );

  useEffect(() => {
    void store.loadInfo();
    void store.renew();
    void store.ensureAuth().catch((e) => console.warn('[reader] 授权检查失败：', e));
    const renewTimer = setInterval(() => {
      void store.renew();
    }, AUTH_RENEW_MS);
    const watchTimer = setInterval(() => {
      void store.watch();
    }, AUTH_WATCH_MS);
    const onVisibility = () => {
      if (!document.hidden) void store.watch();
    };
    document.addEventListener('visibilitychange', onVisibility);
    return () => {
      clearInterval(renewTimer);
      clearInterval(watchTimer);
      document.removeEventListener('visibilitychange', onVisibility);
    };
  }, [store]);

  const setPromptHandler = useCallback(
    (fn: AuthPrompt | null) => {
      store.setPrompt(fn);
    },
    [store],
  );

  const value = useMemo<AuthContextValue>(
    () => ({ store, version, setPromptHandler }),
    [store, version, setPromptHandler],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error('useAuth 必须在 AuthProvider 内使用');
  return ctx;
}
