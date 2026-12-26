// SPDX-License-Identifier: AGPL-3.0-only
// SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
/* 阅读整页应用：目录、搜索、正文与阅读外观。 */

import { useState } from 'react';
import { Type } from 'lucide-react';
import { createApi } from '../../api/client';
import { createTransport } from '../../kernel/transport';
import { ServicesProvider } from '../../services/ServicesContext';
import { AppearanceProvider } from '../../features/appearance/AppearanceContext';
import { AppearancePanel } from '../../features/appearance/AppearancePanel';
import { OverlayProvider, useOverlay } from '../../features/overlay/OverlayContext';
import { createCounts } from '../../features/reader/counts';
import { createDataStream } from '../../features/reader/dataStream';
import { ReaderPage } from '../../features/reader/ReaderPage';

function ReaderRail() {
  const { togglePanel } = useOverlay();
  return (
    <aside id="rail" aria-label="阅读设置">
      <div className="rail-group rail-top" />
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
      </div>
    </aside>
  );
}

export default function ReaderApp() {
  const [services] = useState(() => {
    const transport = createTransport({ authorize: () => Promise.resolve(false) });
    const api = createApi(transport);
    return {
      transport,
      api,
      dataStream: createDataStream({ api }),
      counts: createCounts({ api }),
    };
  });

  return (
    <ServicesProvider services={services}>
      <OverlayProvider>
        <AppearanceProvider>
          <ReaderPage />
          <AppearancePanel />
          <ReaderRail />
        </AppearanceProvider>
      </OverlayProvider>
    </ServicesProvider>
  );
}
