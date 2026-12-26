import { describe, expect, it, vi } from 'vitest';
import { createTransport } from './transport';

function jsonResponse(data: unknown, init: ResponseInit = {}): Response {
  return new Response(JSON.stringify(data), {
    status: 200,
    headers: { 'Content-Type': 'application/json' },
    ...init,
  });
}

function ndjsonResponse(chunks: string[]): Response {
  const encoder = new TextEncoder();
  const body = new ReadableStream<Uint8Array>({
    start(controller) {
      for (const chunk of chunks) controller.enqueue(encoder.encode(chunk));
      controller.close();
    },
  });
  return new Response(body, { status: 200 });
}

describe('createTransport', () => {
  it('401 时触发一次授权并重试原请求', async () => {
    const fetchImpl = vi
      .fn<typeof fetch>()
      .mockResolvedValueOnce(jsonResponse({ error: '未授权' }, { status: 401 }))
      .mockResolvedValueOnce(jsonResponse({ ok: true }));
    const authorize = vi.fn(async () => true);
    const transport = createTransport({ authorize, fetchImpl });

    const data = await transport.getJson<{ ok: boolean }>('/api/tree');

    expect(data).toEqual({ ok: true });
    expect(authorize).toHaveBeenCalledTimes(1);
    expect(fetchImpl).toHaveBeenCalledTimes(2);
  });

  it('授权被拒时抛出统一未授权错误且不再重试', async () => {
    const fetchImpl = vi
      .fn<typeof fetch>()
      .mockResolvedValue(jsonResponse({ error: '未授权' }, { status: 401 }));
    const authorize = vi.fn(async () => false);
    const transport = createTransport({ authorize, fetchImpl });

    await expect(transport.get('/api/tree')).rejects.toThrow('未授权：请先在授权面板申请');
    expect(fetchImpl).toHaveBeenCalledTimes(1);
  });

  it('authRetry=false 时 401 直接交给调用方处理', async () => {
    const fetchImpl = vi
      .fn<typeof fetch>()
      .mockResolvedValue(jsonResponse({ error: '未授权' }, { status: 401 }));
    const authorize = vi.fn(async () => true);
    const transport = createTransport({ authorize, fetchImpl });

    const r = await transport.get('/api/auth/check', { authRetry: false });
    expect(r.status).toBe(401);
    expect(authorize).not.toHaveBeenCalled();
  });

  it('非 2xx JSON 错误响应优先使用服务端 error 字段', async () => {
    const fetchImpl = vi
      .fn<typeof fetch>()
      .mockResolvedValue(jsonResponse({ error: '路径不合法' }, { status: 403 }));
    const transport = createTransport({ authorize: async () => true, fetchImpl });

    await expect(transport.getJson('/api/chapter')).rejects.toThrow('路径不合法');
  });

  it('post 发 JSON 字符串并带 Content-Type', async () => {
    const fetchImpl = vi.fn<typeof fetch>().mockResolvedValue(jsonResponse({ ok: true }));
    const transport = createTransport({ authorize: async () => true, fetchImpl });

    await transport.postJson('/api/tasks', { type: 'export', params: { x: 1 } });

    const [url, init] = fetchImpl.mock.calls[0]!;
    expect(url).toBe('/api/tasks');
    expect(init?.method).toBe('POST');
    expect(init?.headers).toEqual({
      'Content-Type': 'application/json',
      'X-Requested-With': 'LectoraWebview',
    });
    expect(init?.body).toBe(JSON.stringify({ type: 'export', params: { x: 1 } }));
  });

  it('openRows 按 head / item 分发 NDJSON 行', async () => {
    const fetchImpl = vi.fn<typeof fetch>().mockResolvedValue(
      ndjsonResponse([
        '{"total":2}\n{"path":"a"}\n',
        '{"path":"b"}\n{"done":true}\n',
      ]),
    );
    const transport = createTransport({ authorize: async () => true, fetchImpl });
    const heads: unknown[] = [];
    const items: unknown[] = [];

    await transport.openRows('/api/tree?offset=0', {
      onHead: (h) => heads.push(h),
      onItem: (item) => items.push(item),
    });

    expect(heads).toEqual([{ total: 2 }]);
    expect(items).toEqual([{ path: 'a' }, { path: 'b' }]);
  });
});
