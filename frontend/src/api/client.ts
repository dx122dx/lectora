// SPDX-License-Identifier: AGPL-3.0-only
// SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
/* 类型化 API 收口：所有接口路径与请求/响应形态集中在这里。 */

import type { RequestOptions, Transport } from '../kernel/transport';
import type { StreamHandlers } from '../kernel/stream';
import type {
  AuthInfo,
  AuthPermissionsResponse,
  AuthRequestPayload,
  ChapterData,
  ChapterFetchResult,
  CountsResponse,
  HttpResult,
  SearchHit,
  StreamHead,
  TaskCreateResult,
  TaskInfo,
  TaskSchema,
  TaskType,
  TreeNode,
} from './types';

function taskQuery(kind: string, key: string): string {
  return (
    '/api/task?kind=' + encodeURIComponent(kind) + '&key=' + encodeURIComponent(key)
  );
}

async function errorMessage(r: Response): Promise<string | undefined> {
  try {
    const d = (await r.json()) as { error?: unknown };
    return typeof d?.error === 'string' ? d.error : undefined;
  } catch {
    return undefined;
  }
}

async function httpResult<T>(r: Response): Promise<HttpResult<T>> {
  if (!r.ok) {
    return { ok: false, status: r.status, error: await errorMessage(r) };
  }
  try {
    const data = (await r.json()) as T;
    return { ok: true, status: r.status, data };
  } catch {
    return { ok: true, status: r.status };
  }
}

export interface Api {
  nodeFeedKey(path: string): string;
  openChildrenRows(
    path: string,
    offset: number,
    handlers: StreamHandlers<TreeNode, StreamHead>,
    opts?: RequestOptions,
  ): Promise<void>;
  openSearchRows(
    q: string,
    offset: number,
    handlers: StreamHandlers<SearchHit, StreamHead>,
    opts?: RequestOptions,
  ): Promise<void>;
  getCounts(paths: string[], opts?: RequestOptions): Promise<CountsResponse>;
  getChapter(path: string, opts?: RequestOptions): Promise<ChapterFetchResult>;
  getPlaceholder(path: string, opts?: RequestOptions): Promise<TaskInfo>;

  checkAuth(opts?: RequestOptions): Promise<HttpResult<{ authed?: boolean }>>;
  getAuthInfo(opts?: RequestOptions): Promise<HttpResult<AuthInfo>>;
  getAuthPermissions(opts?: RequestOptions): Promise<HttpResult<AuthPermissionsResponse>>;
  checkCovers(permissions: string[], opts?: RequestOptions): Promise<HttpResult<{ covered?: boolean }>>;
  requestAuth(payload: AuthRequestPayload, opts?: RequestOptions): Promise<HttpResult<unknown>>;
  renewAuth(opts?: RequestOptions): Promise<HttpResult<unknown>>;
  revokeAuth(opts?: RequestOptions): Promise<HttpResult<unknown>>;

  listTasks(opts?: RequestOptions): Promise<TaskInfo[]>;
  getTask(kind: string, key: string, opts?: RequestOptions): Promise<TaskInfo>;
  getTaskTypes(opts?: RequestOptions): Promise<TaskType[]>;
  getTaskSchema(typeId: string, params: Record<string, unknown>, opts?: RequestOptions): Promise<TaskSchema>;
  createTask(
    typeId: string,
    params: Record<string, unknown>,
    opts?: RequestOptions,
  ): Promise<TaskCreateResult>;
  cancelTask(kind: string, key: string, opts?: RequestOptions): Promise<unknown>;
  deleteTask(kind: string, key: string, opts?: RequestOptions): Promise<unknown>;
}

export function createApi(transport: Transport): Api {
  const noRetry: RequestOptions = { authRetry: false };

  return {
    nodeFeedKey(path) {
      return path ? `node:${path}` : 'tree';
    },

    openChildrenRows(path, offset, handlers, opts) {
      const url = path
        ? '/api/node?path=' + encodeURIComponent(path) + '&offset=' + offset
        : '/api/tree?offset=' + offset;
      return transport.openRows<TreeNode, StreamHead>(url, handlers, opts);
    },

    openSearchRows(q, offset, handlers, opts) {
      const url = '/api/search?q=' + encodeURIComponent(q) + '&offset=' + offset;
      return transport.openRows<SearchHit, StreamHead>(url, handlers, opts);
    },

    getCounts(paths, opts) {
      const qs = paths.map((p) => 'paths=' + encodeURIComponent(p)).join('&');
      return transport.getJson<CountsResponse>('/api/count?' + qs, opts);
    },

    async getChapter(path, opts) {
      const r = await transport.get('/api/chapter?path=' + encodeURIComponent(path), opts);
      if (!r.ok) {
        return { ok: false, status: r.status, error: await errorMessage(r) };
      }
      const chapter = (await r.json()) as ChapterData;
      return { ok: true, status: r.status, chapter };
    },

    getPlaceholder(path, opts) {
      return transport.getJson<TaskInfo>(taskQuery('placeholder', path), opts);
    },

    checkAuth(opts) {
      return transport
        .get('/api/auth/check', { ...noRetry, ...opts })
        .then((r) => httpResult<{ authed?: boolean }>(r));
    },

    getAuthInfo(opts) {
      return transport
        .get('/api/auth/info', { ...noRetry, ...opts })
        .then((r) => httpResult<AuthInfo>(r));
    },

    getAuthPermissions(opts) {
      return transport
        .get('/api/auth/permissions', { ...noRetry, ...opts })
        .then((r) => httpResult<AuthPermissionsResponse>(r));
    },

    checkCovers(permissions, opts) {
      const query = encodeURIComponent(permissions.join(','));
      return transport
        .get('/api/auth/covers?permissions=' + query, { ...noRetry, ...opts })
        .then((r) => httpResult<{ covered?: boolean }>(r));
    },

    requestAuth(payload, opts) {
      return transport
        .post('/api/auth/request', payload, { ...noRetry, ...opts })
        .then((r) => httpResult<unknown>(r));
    },

    renewAuth(opts) {
      return transport
        .post('/api/auth/renew', undefined, { ...noRetry, ...opts })
        .then((r) => httpResult<unknown>(r));
    },

    revokeAuth(opts) {
      return transport
        .post('/api/auth/revoke', undefined, { ...noRetry, ...opts })
        .then((r) => httpResult<unknown>(r));
    },

    listTasks(opts) {
      return transport.getJson<TaskInfo[]>('/api/tasks', opts);
    },

    getTask(kind, key, opts) {
      return transport.getJson<TaskInfo>(taskQuery(kind, key), opts);
    },

    getTaskTypes(opts) {
      return transport.getJson<TaskType[]>('/api/task-types', opts);
    },

    getTaskSchema(typeId, params, opts) {
      return transport.postJson<TaskSchema>(
        '/api/task-types/schema',
        { type: typeId, params },
        opts,
      );
    },

    createTask(typeId, params, opts) {
      return transport.postJson<TaskCreateResult>(
        '/api/tasks',
        { type: typeId, params },
        opts,
      );
    },

    cancelTask(kind, key, opts) {
      return transport.postJson<unknown>('/api/tasks/cancel', { kind, key }, opts);
    },

    deleteTask(kind, key, opts) {
      return transport.postJson<unknown>('/api/tasks/delete', { kind, key }, opts);
    },
  };
}
