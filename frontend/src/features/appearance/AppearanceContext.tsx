// SPDX-License-Identifier: AGPL-3.0-only
// SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
/* 外观设置：主题 / 字号 / 行距 / 版式 + 本地持久化。 */

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from 'react';
import { readJson, writeJson } from '../../kernel/storage';

export const APPEARANCE_KEY = 'lgqm.appearance';

export interface ThemeOption {
  id: string;
  name: string;
  a: string;
  b: string;
}

export const THEMES: ThemeOption[] = [
  { id: 'default', name: '米黄', a: '#f5f2ea', b: '#3b6ea5' },
  { id: 'light', name: '明亮', a: '#ffffff', b: '#2563eb' },
  { id: 'green', name: '护眼', a: '#d9e8d2', b: '#3f7a3a' },
  { id: 'dark', name: '暗黑', a: '#1e2126', b: '#6ea8fe' },
];

export const FS_MIN = 12;
export const FS_MAX = 32;
export const FS_DEFAULT = 16;
export const LH_DEFAULT = 1.9;

export interface AppearanceState {
  theme: string;
  fs: number;
  lh: number;
  wide: boolean;
}

export function loadAppearance(): AppearanceState {
  const base: AppearanceState = {
    theme: 'default',
    fs: FS_DEFAULT,
    lh: LH_DEFAULT,
    wide: false,
  };
  const saved = readJson<Record<string, unknown> | null>(APPEARANCE_KEY, null);
  if (saved && typeof saved === 'object') {
    const theme = typeof saved.theme === 'string' ? saved.theme : base.theme;
    if (THEMES.some((t) => t.id === theme)) base.theme = theme;
    const rawFs = Number.parseInt(String(saved.fs ?? ''), 10);
    base.fs = Math.min(FS_MAX, Math.max(FS_MIN, Number.isFinite(rawFs) ? rawFs : FS_DEFAULT));
    const rawLh = Number.parseFloat(String(saved.lh ?? ''));
    base.lh = Math.min(2.6, Math.max(1.2, Number.isFinite(rawLh) ? rawLh : LH_DEFAULT));
    base.wide = Boolean(saved.wide);
  }
  return base;
}

function isNarrow(): boolean {
  return typeof window !== 'undefined' && window.matchMedia
    ? window.matchMedia('(max-width:900px)').matches
    : false;
}

export interface AppearanceContextValue {
  state: AppearanceState;
  setTheme: (theme: string) => void;
  changeFs: (delta: number) => void;
  setLh: (lh: number) => void;
  resetFont: () => void;
  setWide: (wide: boolean) => void;
  closeSideIfNarrow: () => void;
}

const AppearanceContext = createContext<AppearanceContextValue | null>(null);

export function AppearanceProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<AppearanceState>(loadAppearance);

  useEffect(() => {
    const root = document.documentElement;
    root.setAttribute('data-theme', state.theme);
    root.style.setProperty('--reader-fs', `${state.fs}px`);
    root.style.setProperty('--reader-lh', String(state.lh));
    document.body.classList.toggle('wide', state.wide);
    writeJson(APPEARANCE_KEY, state);
  }, [state]);

  const setTheme = useCallback((theme: string) => {
    if (!THEMES.some((t) => t.id === theme)) return;
    setState((prev) => ({ ...prev, theme }));
  }, []);

  const changeFs = useCallback((delta: number) => {
    setState((prev) => ({
      ...prev,
      fs: Math.min(FS_MAX, Math.max(FS_MIN, prev.fs + delta)),
    }));
  }, []);

  const setLh = useCallback((lh: number) => {
    const value = Number.isFinite(lh) ? lh : LH_DEFAULT;
    setState((prev) => ({ ...prev, lh: Math.min(2.6, Math.max(1.2, value)) }));
  }, []);

  const resetFont = useCallback(() => {
    setState((prev) => ({ ...prev, fs: FS_DEFAULT, lh: LH_DEFAULT }));
  }, []);

  const setWide = useCallback((wide: boolean) => {
    setState((prev) => ({ ...prev, wide }));
  }, []);

  const closeSideIfNarrow = useCallback(() => {
    if (isNarrow()) document.body.classList.add('side-hidden');
  }, []);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (!(e.ctrlKey || e.metaKey)) return;
      if (e.key === '=' || e.key === '+') {
        e.preventDefault();
        changeFs(1);
      } else if (e.key === '-' || e.key === '_') {
        e.preventDefault();
        changeFs(-1);
      } else if (e.key === '0') {
        e.preventDefault();
        resetFont();
      }
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [changeFs, resetFont]);

  const value = useMemo<AppearanceContextValue>(
    () => ({
      state,
      setTheme,
      changeFs,
      setLh,
      resetFont,
      setWide,
      closeSideIfNarrow,
    }),
    [state, setTheme, changeFs, setLh, resetFont, setWide, closeSideIfNarrow],
  );

  return <AppearanceContext.Provider value={value}>{children}</AppearanceContext.Provider>;
}

export function useAppearance(): AppearanceContextValue {
  const ctx = useContext(AppearanceContext);
  if (!ctx) throw new Error('useAppearance 必须在 AppearanceProvider 内使用');
  return ctx;
}
