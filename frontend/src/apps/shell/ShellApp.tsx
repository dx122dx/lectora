// SPDX-License-Identifier: AGPL-3.0-only
// SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
/* Web 阅读器外壳：宿主导航、整页应用挂载、声明式面板与浏览器授权。 */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { BookOpen, Box, KeyRound, ListTodo } from 'lucide-react';
import { createApi, type Api } from '../../api/client';
import type { UiPage, UiPanel, UiPanelAction } from '../../api/types';
import { createTransport } from '../../kernel/transport';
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

function panelValue(value: string, data: unknown): string {
  if (!value.startsWith('$')) return value;
  const path = value.slice(1).replace(/^\./, '');
  if (!path) return data === undefined || data === null ? '' : String(data);
  let cur: unknown = data;
  for (const seg of path.split('.')) {
    if (cur === null || cur === undefined || typeof cur !== 'object') return '';
    cur = (cur as Record<string, unknown>)[seg];
  }
  if (cur === null || cur === undefined) return '';
  return typeof cur === 'object' ? JSON.stringify(cur) : String(cur);
}

function PanelCard({ panel, api }: { panel: UiPanel; api: Api }) {
  const [data, setData] = useState<unknown>(null);
  const [msg, setMsg] = useState('');
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    if (!panel.source) return;
    try {
      setMsg('');
      const got = await api.invokeUri<unknown>(panel.source);
      setData(got);
    } catch (e) {
      setMsg(msgOf(e));
    }
  }, [api, panel.source]);

  useEffect(() => {
    if (!panel.source) return;
    let alive = true;
    api
      .invokeUri<unknown>(panel.source)
      .then((got) => {
        if (alive) setData(got);
      })
      .catch((e) => {
        if (alive) setMsg(msgOf(e));
      });
    return () => {
      alive = false;
    };
  }, [api, panel.source]);

  async function runAction(action: UiPanelAction) {
    if (action.confirm && !window.confirm(action.confirm)) return;
    setBusy(true);
    setMsg('');
    try {
      await api.invokeUri(action.uri);
      await load();
    } catch (e) {
      setMsg(msgOf(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="ui-panel" data-panel-id={panel.id}>
      <h3 className="ui-panel-title">{panel.title || panel.name}</h3>
      {panel.description ? <p className="ui-panel-desc">{panel.description}</p> : null}
      {panel.blocks.map((block, i) => {
        if (block.type === 'text') {
          return (
            <p key={i} className="ui-panel-text">
              {block.text}
            </p>
          );
        }
        if (block.type === 'fields') {
          return (
            <dl key={i} className="ui-panel-fields">
              {(block.fields ?? []).map((f, j) => (
                <div key={j} className="ui-panel-field">
                  <dt>{f.label}</dt>
                  <dd>{panelValue(f.value, data)}</dd>
                </div>
              ))}
            </dl>
          );
        }
        return (
          <div key={i} className="ui-panel-actions">
            {(block.actions ?? []).map((a, j) => (
              <button
                key={j}
                type="button"
                disabled={busy}
                onClick={() => void runAction(a)}
              >
                {a.label}
              </button>
            ))}
          </div>
        );
      })}
      {msg ? <div className="ui-panel-msg">{msg}</div> : null}
    </section>
  );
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
  const { togglePanel } = useOverlay();
  const [pages, setPages] = useState<UiPage[]>([]);
  const [panels, setPanels] = useState<UiPanel[]>([]);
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
        setPanels(ui.panels ?? []);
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
        {panels.length ? (
          <aside id="shell-panels" aria-label="信息面板">
            {panels.map((p) => (
              <PanelCard key={p.id} panel={p} api={api} />
            ))}
          </aside>
        ) : null}
      </div>
      <AuthPanel />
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
      <AuthProvider store={authStore}>
        <ShellLayout api={api} />
      </AuthProvider>
    </OverlayProvider>
  );
}
