// SPDX-License-Identifier: AGPL-3.0-only
// SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
/* 应用装配：服务、面板、路由与右侧快捷栏。 */

import { useState } from 'react';
import { BookOpen, KeyRound, ListTodo, Type } from 'lucide-react';
import { HashRouter, Route, Routes, useLocation, useNavigate } from 'react-router-dom';
import { createApi } from './api/client';
import { createTransport } from './kernel/transport';
import { ServicesProvider } from './services/ServicesContext';
import { OverlayProvider, useOverlay } from './features/overlay/OverlayContext';
import { AppearanceProvider } from './features/appearance/AppearanceContext';
import { AppearancePanel } from './features/appearance/AppearancePanel';
import { AuthProvider, useAuth } from './features/auth/AuthContext';
import { AuthPanel } from './features/auth/AuthPanel';
import { createAuthStore } from './features/auth/authStore';
import { createDataStream } from './features/reader/dataStream';
import { createCounts } from './features/reader/counts';
import { ReaderPage } from './features/reader/ReaderPage';
import { TasksPage } from './features/tasks/TasksPage';

function Shell() {
  const navigate = useNavigate();
  const { pathname } = useLocation();
  const onTasks = pathname === '/tasks';
  const { togglePanel } = useOverlay();
  const { store } = useAuth();
  const needAuth = !store.info.authorized;

  return (
    <>
      <aside id="rail" aria-label="快捷操作">
        <div className="rail-group rail-top">
          <button
            id="btn-reader"
            type="button"
            title="阅读"
            aria-label="阅读"
            className={onTasks ? undefined : 'on'}
            aria-current={onTasks ? undefined : 'page'}
            onClick={() => navigate('/reader')}
          >
            <BookOpen size={20} />
          </button>
          <button
            id="btn-tasks"
            type="button"
            title="任务"
            aria-label="任务"
            className={onTasks ? 'on' : undefined}
            aria-current={onTasks ? 'page' : undefined}
            onClick={() => navigate('/tasks')}
          >
            <ListTodo size={20} />
          </button>
        </div>
        <div className="rail-group rail-bottom">
          <button
            id="btn-appear"
            type="button"
            title="阅读设置"
            aria-label="阅读设置"
            onClick={() => togglePanel('appear')}
          >
            <Type size={20} />
          </button>
          <button
            id="btn-auth"
            type="button"
            title="授权管理"
            aria-label="授权管理"
            className={needAuth ? 'need' : undefined}
            onClick={() => togglePanel('auth')}
          >
            <KeyRound size={20} />
          </button>
        </div>
      </aside>
      <Routes>
        <Route path="/tasks" element={<TasksPage />} />
        <Route path="*" element={<ReaderPage />} />
      </Routes>
      <AppearancePanel />
      <AuthPanel />
    </>
  );
}

export default function App() {
  const [{ services, authStore }] = useState(() => {
    let store: ReturnType<typeof createAuthStore> | null = null;
    const transport = createTransport({
      authorize: () => (store ? store.ensureAuth() : Promise.resolve(false)),
    });
    const api = createApi(transport);
    store = createAuthStore({
      api,
      isPanelOpen: () =>
        Boolean(document.getElementById('auth-panel')?.classList.contains('show')),
    });
    const authStore = store;
    return {
      authStore,
      services: {
        transport,
        api,
        dataStream: createDataStream({ api }),
        counts: createCounts({ api }),
      },
    };
  });

  return (
    <HashRouter>
      <ServicesProvider services={services}>
        <OverlayProvider>
          <AppearanceProvider>
            <AuthProvider store={authStore}>
              <Shell />
            </AuthProvider>
          </AppearanceProvider>
        </OverlayProvider>
      </ServicesProvider>
    </HashRouter>
  );
}
