// SPDX-License-Identifier: AGPL-3.0-only
// SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
/* 类型化 API 收口：授权端点 + 通用 URI 网关。 */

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
  RootInfo,
  SearchHit,
  StreamHead,
  TaskCreateResult,
  TaskInfo,
  TaskSchema,
  TaskType,
  TreeNode,
  UiResponse,
} from './types';

interface Envelope<T> {
  kind: string;
  data: T;
}

function withQuery(uri: string, params?: Record<string, unknown>): string {
  if (!params) return uri;
  const usp = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== null) usp.append(k, String(v));
  }
  const q = usp.toString();
  if (!q) return uri;
  return uri + (uri.includes('?') ? '&' : '?') + q;
}

export function uriRequestPath(uri: string, params?: Record<string, unknown>): string {
  return '/api/uri?uri=' + encodeURIComponent(withQuery(uri, params));
}

function enc(value: string): string {
  return encodeURIComponent(value);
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

  getUi(opts?: RequestOptions): Promise<UiResponse>;
  invokeUri<T = unknown>(uri: string, params?: Record<string, unknown>, opts?: RequestOptions): Promise<T>;
}

export function createApi(transport: Transport): Api {
  const noRetry: RequestOptions = { authRetry: false };

  async function gatewayGet<T>(uri: string, params?: Record<string, unknown>, opts?: RequestOptions): Promise<T> {
    const env = await transport.getJson<Envelope<T>>(uriRequestPath(uri, params), opts);
    return env.data;
  }

  async function gatewayPost<T>(uri: string, params?: Record<string, unknown>, opts?: RequestOptions): Promise<T> {
    const env = await transport.postJson<Envelope<T>>('/api/uri', { uri, params: params ?? {} }, opts);
    return env.data;
  }

  function fetchPlaceholder(path: string, opts?: RequestOptions): Promise<TaskInfo> {
    return gatewayGet<TaskInfo>('get://task/item/placeholder/' + enc(path), undefined, opts);
  }

  return {
    nodeFeedKey(path) {
      return path ? `node:${path}` : 'tree';
    },

    async openChildrenRows(path, offset, handlers, opts) {
      const uri = 'library://content/' + path;
      let root: RootInfo | undefined;
      if (!path) {
        try {
          const r = await transport.get(uriRequestPath('get://content/'), opts);
          if (r.ok) {
            const env = (await r.json()) as Envelope<ChapterData>;
            const ch = env.data ?? {};
            root = {
              kind: ch.is_dir ? 'dir' : 'md',
              name: ch.name,
              path: ch.path,
              title: ch.title,
              description: ch.description,
            };
          }
        } catch {
          root = undefined;
        }
      }
      const request = uriRequestPath(uri, {
        query: 'children',
        iter: '1',
        offset,
      });
      return transport.openRows<TreeNode, StreamHead>(
        request,
        {
          onHead: (head) => handlers.onHead?.({ ...head, ...(root ? { root } : {}) }),
          onItem: handlers.onItem,
        },
        opts,
      );
    },

    openSearchRows(q, offset, handlers, opts) {
      const request = uriRequestPath('library://content/', {
        query: 'search',
        iter: '1',
        q,
        offset,
      });
      return transport.openRows<SearchHit, StreamHead>(request, handlers, opts);
    },

    async getCounts(paths, opts) {
      const counts: Record<string, number> = {};
      await Promise.all(
        paths.map(async (p) => {
          try {
            const data = await gatewayGet<{ counts?: Record<string, number> }>(
              'library://content/' + p,
              { query: 'count' },
              opts,
            );
            const got = Object.values(data?.counts ?? {})[0];
            if (got !== undefined) counts[p] = Number(got);
          } catch {
            // 单条取不到不拖垮整批。
          }
        }),
      );
      return { counts };
    },

    async getChapter(path, opts) {
      try {
        const snap = await fetchPlaceholder(path, opts);
        if (snap && snap.state === 'running') {
          return { ok: true, status: 200, chapter: { state: 'loading', path } };
        }
      } catch {
        // 无占位符任务 / 权限不足时继续按普通章节读取。
      }
      const r = await transport.get(uriRequestPath('get://content/' + path), opts);
      if (!r.ok) {
        return { ok: false, status: r.status, error: await errorMessage(r) };
      }
      const env = (await r.json()) as Envelope<ChapterData>;
      const raw = env.data ?? {};
      const meta =
        raw.meta && typeof raw.meta === 'object'
          ? (raw.meta as Record<string, unknown>)
          : {};
      const chain = Array.isArray(raw.chain)
        ? raw.chain
            .filter((x): x is Record<string, unknown> => Boolean(x) && typeof x === 'object')
            .map((x) => ({
              name: typeof x.name === 'string' ? x.name : '',
              title: typeof x.title === 'string' ? x.title : '',
            }))
        : [];
      let nav:
        | { index?: number; total?: number; prev?: string | null; next?: string | null }
        | undefined;
      try {
        nav = await gatewayGet('library://content/' + path, { query: 'nav' }, opts);
      } catch {
        nav = undefined;
      }
      const chapter: ChapterData = {
        path: raw.path ?? path,
        title: String(raw.title ?? ''),
        name: String(raw.name ?? ''),
        author: String(meta.author ?? ''),
        description: String(meta.description ?? ''),
        chain,
        html: typeof raw.html === 'string' ? raw.html : '',
        is_dir: Boolean(raw.is_dir),
        ...(nav
          ? {
              index: nav.index,
              total: nav.total,
              prev: nav.prev,
              next: nav.next,
            }
          : {}),
      };
      return { ok: true, status: r.status, chapter };
    },

    getPlaceholder(path, opts) {
      return fetchPlaceholder(path, opts);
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
      return gatewayGet<TaskInfo[]>('get://task/list', undefined, opts);
    },

    getTask(kind, key, opts) {
      return gatewayGet<TaskInfo>(`get://task/item/${enc(kind)}/${enc(key)}`, undefined, opts);
    },

    getTaskTypes(opts) {
      return gatewayGet<TaskType[]>('get://task/types', undefined, opts);
    },

    getTaskSchema(typeId, params, opts) {
      return gatewayPost<TaskSchema>(
        `get://task/type/${enc(typeId)}/schema`,
        { params },
        opts,
      );
    },

    createTask(typeId, params, opts) {
      return gatewayPost<TaskCreateResult>(
        `get://task/create/${enc(typeId)}`,
        { params },
        opts,
      );
    },

    cancelTask(kind, key, opts) {
      return gatewayPost<unknown>(`get://task/cancel/${enc(kind)}/${enc(key)}`, {}, opts);
    },

    deleteTask(kind, key, opts) {
      return gatewayPost<unknown>(`get://task/delete/${enc(kind)}/${enc(key)}`, {}, opts);
    },

    getUi(opts) {
      return transport.getJson<UiResponse>('/api/ui', opts);
    },

    invokeUri<T = unknown>(uri: string, params?: Record<string, unknown>, opts?: RequestOptions) {
      return gatewayPost<T>(uri, params, opts);
    },
  };
}
