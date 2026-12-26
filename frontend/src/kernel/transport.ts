// SPDX-License-Identifier: AGPL-3.0-only
// SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
/* 唯一 HTTP 出口：401 触发授权并单飞重试、错误归一、JSON 与流两种形态。 */

import { readNdjson, type StreamHandlers } from './stream';

export interface RequestOptions {
  method?: string;
  body?: unknown;
  headers?: Record<string, string>;
  signal?: AbortSignal;
  authRetry?: boolean;
}

export interface Transport {
  get(path: string, opts?: RequestOptions): Promise<Response>;
  post(path: string, body?: unknown, opts?: RequestOptions): Promise<Response>;
  getJson<T>(path: string, opts?: RequestOptions): Promise<T>;
  postJson<T>(path: string, body?: unknown, opts?: RequestOptions): Promise<T>;
  openRows<T, H = unknown>(
    path: string,
    handlers: StreamHandlers<T, H>,
    opts?: RequestOptions,
  ): Promise<void>;
}

export interface TransportDeps {
  authorize: () => Promise<boolean>;
  fetchImpl?: (input: string, init?: RequestInit) => Promise<Response>;
}

export function createTransport({ authorize, fetchImpl }: TransportDeps): Transport {
  const doFetch = fetchImpl ?? ((input: string, init?: RequestInit) => fetch(input, init));

  async function request(
    path: string,
    { method = 'GET', body, headers, signal, authRetry = true }: RequestOptions = {},
  ): Promise<Response> {
    const finalHeaders: Record<string, string> = {
      'X-Requested-With': 'LectoraWebview',
      ...(headers ?? {}),
    };
    const init: RequestInit = { method, signal, headers: finalHeaders };
    if (body !== undefined) {
      init.body = typeof body === 'string' ? body : JSON.stringify(body);
    }
    let r = await doFetch(path, init);
    if (r.status === 401 && authRetry) {
      const ok = await authorize();
      if (!ok) throw new Error('未授权：请先在授权面板申请');
      r = await doFetch(path, init);
    }
    return r;
  }

  async function errorFrom(r: Response): Promise<Error> {
    let msg = `HTTP ${r.status}`;
    try {
      const d = (await r.json()) as { error?: unknown };
      if (d && typeof d.error === 'string') msg = d.error;
    } catch {
      // 非 JSON 错误响应沿用状态码文案。
    }
    return new Error(msg);
  }

  async function jsonOf<T>(r: Response): Promise<T> {
    if (!r.ok) throw await errorFrom(r);
    return (await r.json()) as T;
  }

  function get(path: string, opts: RequestOptions = {}): Promise<Response> {
    const { signal, authRetry = true } = opts;
    return request(path, { signal, authRetry });
  }

  function post(path: string, body?: unknown, opts: RequestOptions = {}): Promise<Response> {
    const { signal, authRetry = true, headers } = opts;
    return request(path, {
      method: 'POST',
      body,
      signal,
      authRetry,
      headers: { 'Content-Type': 'application/json', ...(headers ?? {}) },
    });
  }

  async function getJson<T>(path: string, opts?: RequestOptions): Promise<T> {
    return jsonOf<T>(await get(path, opts));
  }

  async function postJson<T>(path: string, body?: unknown, opts?: RequestOptions): Promise<T> {
    return jsonOf<T>(await post(path, body, opts));
  }

  async function openRows<T, H = unknown>(
    path: string,
    handlers: StreamHandlers<T, H>,
    opts: RequestOptions = {},
  ): Promise<void> {
    const r = await get(path, opts);
    if (!r.ok) throw await errorFrom(r);
    await readNdjson<T, H>(r, handlers, { signal: opts.signal });
  }

  return { get, post, getJson, postJson, openRows };
}
