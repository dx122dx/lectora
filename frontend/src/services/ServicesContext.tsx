// SPDX-License-Identifier: AGPL-3.0-only
// SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
/* 全局服务：HTTP transport、类型化 API 与跨页共享的流/计数缓存。 */

import { createContext, useContext, type ReactNode } from 'react';
import type { Api } from '../api/client';
import type { Transport } from '../kernel/transport';
import type { CountsStore } from '../features/reader/counts';
import type { DataStream } from '../features/reader/dataStream';

export interface Services {
  transport: Transport;
  api: Api;
  dataStream: DataStream;
  counts: CountsStore;
}

const ServicesContext = createContext<Services | null>(null);

export function ServicesProvider({
  services,
  children,
}: {
  services: Services;
  children: ReactNode;
}) {
  return <ServicesContext.Provider value={services}>{children}</ServicesContext.Provider>;
}

export function useServices(): Services {
  const ctx = useContext(ServicesContext);
  if (!ctx) throw new Error('useServices 必须在 ServicesProvider 内使用');
  return ctx;
}
