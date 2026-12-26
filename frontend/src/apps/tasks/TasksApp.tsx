// SPDX-License-Identifier: AGPL-3.0-only
// SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
/* 任务整页应用：创建导出/更新任务、查看进度与产物。 */

import { useState } from 'react';
import { createApi } from '../../api/client';
import { createTransport } from '../../kernel/transport';
import { ServicesProvider } from '../../services/ServicesContext';
import { AppearanceProvider } from '../../features/appearance/AppearanceContext';
import { createCounts } from '../../features/reader/counts';
import { createDataStream } from '../../features/reader/dataStream';
import { TasksPage } from '../../features/tasks/TasksPage';

export default function TasksApp() {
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
      <AppearanceProvider>
        <TasksPage />
      </AppearanceProvider>
    </ServicesProvider>
  );
}
