import { describe, expect, it, vi } from 'vitest';
import { pollTask, sleep } from './task';
import { isAbortError } from './view';

describe('task polling', () => {
  it('sleep 在取消时立即拒绝', async () => {
    const ac = new AbortController();
    const promise = sleep(10_000, ac.signal);
    ac.abort();
    await expect(promise).rejects.toSatisfy(isAbortError);
  });

  it('pollTask 持续读取直到状态不再是 running', async () => {
    vi.useFakeTimers();
    const states = [{ state: 'running' }, { state: 'running' }, { state: 'done' }];
    const read = vi.fn(async () => states.shift()!);
    const seen: string[] = [];
    const promise = pollTask(read, {
      intervalMs: 100,
      onState: (s) => seen.push(s.state ?? ''),
    });
    await vi.advanceTimersByTimeAsync(200);
    await expect(promise).resolves.toEqual({ state: 'done' });
    expect(seen).toEqual(['running', 'running', 'done']);
    vi.useRealTimers();
  });
});
