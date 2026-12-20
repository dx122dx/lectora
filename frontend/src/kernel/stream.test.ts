import { describe, expect, it } from 'vitest';
import { readNdjson } from './stream';
import { isAbortError } from './view';

function responseFrom(chunks: string[]): Response {
  const encoder = new TextEncoder();
  const body = new ReadableStream<Uint8Array>({
    start(controller) {
      for (const chunk of chunks) controller.enqueue(encoder.encode(chunk));
      controller.close();
    },
  });
  return new Response(body, { status: 200 });
}

describe('readNdjson', () => {
  it('跨 chunk 拼接并按首行判定 head、过滤 done', async () => {
    const heads: unknown[] = [];
    const items: unknown[] = [];
    await readNdjson(
      responseFrom(['{"root":{"tit', 'le":"根"}}\n{"path":"a"}\n', '{"done":true}\n']),
      { onHead: (h) => heads.push(h), onItem: (i) => items.push(i) },
    );
    expect(heads).toEqual([{ root: { title: '根' } }]);
    expect(items).toEqual([{ path: 'a' }]);
  });

  it('error 行按异常抛出', async () => {
    await expect(
      readNdjson(responseFrom(['{"error":"服务端内部错误"}\n']), {}),
    ).rejects.toThrow('服务端内部错误');
  });

  it('非法 JSON 行抛出解析错误', async () => {
    await expect(readNdjson(responseFrom(['not-json\n']), {})).rejects.toThrow(
      '流数据解析失败',
    );
  });

  it('已取消信号立即中止并抛出 AbortError', async () => {
    const ac = new AbortController();
    ac.abort();
    await expect(
      readNdjson(responseFrom(['{"path":"a"}\n']), {}, { signal: ac.signal }),
    ).rejects.toSatisfy(isAbortError);
  });

  it('响应体不支持流式读取时给出明确提示', async () => {
    const r = { body: null } as unknown as Response;
    await expect(readNdjson(r, {})).rejects.toThrow('浏览器不支持流式读取，请强刷页面');
  });
});
