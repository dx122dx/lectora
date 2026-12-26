// SPDX-License-Identifier: AGPL-3.0-only
// SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
/* 面板协调：互斥显示、点面板外关闭、Esc 关闭。 */

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from 'react';

export type PanelName = 'appear' | 'auth';

export interface OverlayContextValue {
  panel: PanelName | null;
  isOpen: (name: PanelName) => boolean;
  openPanel: (name: PanelName) => void;
  closePanel: () => void;
  togglePanel: (name: PanelName) => void;
}

const OverlayContext = createContext<OverlayContextValue | null>(null);

const PANEL_NAMES: PanelName[] = ['appear', 'auth'];

function isInsidePanel(target: EventTarget | null): boolean {
  if (!(target instanceof Element)) return false;
  return PANEL_NAMES.some((name) => {
    const panelEl = document.getElementById(`${name}-panel`);
    const triggerEl = document.getElementById(`btn-${name}`);
    return Boolean(panelEl?.contains(target) || triggerEl?.contains(target));
  });
}

export function OverlayProvider({ children }: { children: ReactNode }) {
  const [panel, setPanel] = useState<PanelName | null>(null);

  const openPanel = useCallback((name: PanelName) => setPanel(name), []);
  const closePanel = useCallback(() => setPanel(null), []);
  const togglePanel = useCallback(
    (name: PanelName) => setPanel((prev) => (prev === name ? null : name)),
    [],
  );
  const isOpen = useCallback((name: PanelName) => panel === name, [panel]);

  useEffect(() => {
    if (!panel) return;
    const onClick = (e: MouseEvent) => {
      if (isInsidePanel(e.target)) return;
      setPanel(null);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setPanel(null);
    };
    document.addEventListener('click', onClick);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('click', onClick);
      document.removeEventListener('keydown', onKey);
    };
  }, [panel]);

  const value = useMemo<OverlayContextValue>(
    () => ({ panel, isOpen, openPanel, closePanel, togglePanel }),
    [panel, isOpen, openPanel, closePanel, togglePanel],
  );
  return <OverlayContext.Provider value={value}>{children}</OverlayContext.Provider>;
}

export function useOverlay(): OverlayContextValue {
  const ctx = useContext(OverlayContext);
  if (!ctx) throw new Error('useOverlay 必须在 OverlayProvider 内使用');
  return ctx;
}
