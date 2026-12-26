// SPDX-License-Identifier: AGPL-3.0-only
// SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
/* Web 阅读器外壳：宿主导航、整页应用挂载、全局外观与浏览器授权。 */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { BookOpen, Box, KeyRound, ListTodo, Palette } from 'lucide-react';
import { createApi, type Api } from '../../api/client';
import type { UiPage } from '../../api/types';
import { createTransport } from '../../kernel/transport';
import { AppearanceProvider } from '../../features/appearance/AppearanceContext';
import { AppearancePanel } from '../../features/appearance/AppearancePanel';
import { AuthProvider, useAuth } from '../../features/auth/AuthContext';
import { AuthPanel } from '../../features/auth/AuthPanel';
import { createAuthStore } from '../../features/auth/authStore';
import { OverlayProvider, useOverlay } from '../../features/overlay/OverlayContext';

function msgOf(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
}

function PageIcon({ icon }: { icon?: string }) {
  if (icon === 'list-todo') return <ListTodo size={17} />;
  if (icon === 'book-open') return <BookOpen size={17} />;
  return <Box size={17} />;
}

function readHashPage(): string | null {
  const m = window.location.hash.match(/^#\/page\/(.+)$/);
  if (!m) return null;
  try {
    return decodeURIComponent(m[1]!);
  } catch {
    return null;
  }
}

function ShellLayout({ api }: { api: Api }) {
  const { store } = useAuth();
  const { togglePanel, isOpen } = useOverlay();
  const [pages, setPages] = useState<UiPage[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(() => readHashPage());
  const [error, setError] = useState('');
  const frameRef = useRef<HTMLIFrameElement | null>(null);

  useEffect(() => {
    let alive = true;
    void api
      .getUi()
      .then((ui) => {
        if (!alive) return;
        setPages(ui.pages ?? []);
      })
      .catch((e) => {
        if (alive) setError(msgOf(e));
      });
    return () => {
      alive = false;
    };
  }, [api]);

  const selectPage = useCallback((id: string) => {
    setSelectedId(id);
    window.history.replaceState(null, '', '#/page/' + encodeURIComponent(id));
  }, []);

  const navPages = useMemo(() => pages.filter((p) => p.nav !== false), [pages]);
  const selected = useMemo(
    () => pages.find((p) => p.id === selectedId) ?? navPages[0] ?? null,
    [pages, navPages, selectedId],
  );

  useEffect(() => {
    const onHash = () => setSelectedId(readHashPage());
    window.addEventListener('hashchange', onHash);
    return () => window.removeEventListener('hashchange', onHash);
  }, []);

  useEffect(() => {
    const onMessage = (event: MessageEvent) => {
      if (event.source !== frameRef.current?.contentWindow) return;
      const data = event.data as { type?: unknown; page?: unknown } | null;
      if (!data || data.type !== 'lectora:navigate' || typeof data.page !== 'string') return;
      if (pages.some((p) => p.id === data.page)) selectPage(data.page);
    };
    window.addEventListener('message', onMessage);
    return () => window.removeEventListener('message', onMessage);
  }, [pages, selectPage]);

  const authorized = Boolean(store.info.authorized);

  return (
    <div id="shell">
      <header id="shell-bar">
        <div className="shell-brand">临高启明</div>
        <nav id="shell-nav" aria-label="页面">
          {navPages.map((p) => (
            <button
              key={p.id}
              type="button"
              className={selected?.id === p.id ? 'on' : undefined}
              title={p.description || p.title || p.name}
              onClick={() => selectPage(p.id)}
            >
              <PageIcon icon={p.icon} />
              <span>{p.title || p.name}</span>
            </button>
          ))}
        </nav>
        <div className="shell-actions">
          <button
            id="btn-appear"
            type="button"
            className={isOpen('appear') ? 'on' : undefined}
            title="阅读设置"
            onClick={() => togglePanel('appear')}
          >
            <Palette size={17} />
            <span>外观</span>
          </button>
          <button
            id="btn-auth"
            type="button"
            className={authorized ? undefined : 'need'}
            title="授权管理"
            onClick={() => togglePanel('auth')}
          >
            <KeyRound size={17} />
            <span>{authorized ? '已授权' : '授权'}</span>
          </button>
        </div>
      </header>
      <div id="shell-body">
        <main id="shell-main">
          {error ? <div className="shell-empty">{error}</div> : null}
          {!error && !authorized ? (
            <div className="shell-empty">请先完成浏览器授权</div>
          ) : null}
          {!error && authorized && selected ? (
            <iframe
              ref={frameRef}
              key={selected.id}
              id="shell-frame"
              title={selected.title || selected.name}
              src={selected.url}
              sandbox="allow-scripts allow-forms allow-downloads allow-popups allow-same-origin"
            />
          ) : null}
          {!error && authorized && !selected ? (
            <div className="shell-empty">没有可用的页面插件</div>
          ) : null}
        </main>
      </div>
      <AuthPanel />
      <AppearancePanel />
    </div>
  );
}

export default function ShellApp() {
  const [{ api, authStore }] = useState(() => {
    let store: ReturnType<typeof createAuthStore> | null = null;
    const transport = createTransport({
      authorize: () => (store ? store.ensureAuth() : Promise.resolve(false)),
    });
    const client = createApi(transport);
    store = createAuthStore({
      api: client,
      isPanelOpen: () =>
        Boolean(document.getElementById('auth-panel')?.classList.contains('show')),
    });
    return { api: client, authStore: store };
  });

  return (
    <OverlayProvider>
      <AppearanceProvider>
        <AuthProvider store={authStore}>
          <ShellLayout api={api} />
        </AuthProvider>
      </AppearanceProvider>
    </OverlayProvider>
  );
}
