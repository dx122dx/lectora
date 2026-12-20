import { afterEach, describe, expect, it, vi } from 'vitest';
import type { Api } from '../../api/client';
import { createCounts } from './counts';

type ObserverCallback = (entries: IntersectionObserverEntry[], observer: IntersectionObserver) => void;

let observerCallback: ObserverCallback | null = null;
const observeSpy = vi.fn();
const unobserveSpy = vi.fn();

class MockIntersectionObserver {
  root: Element | null = null;
  rootMargin = '';
  thresholds: number[] = [];
  constructor(cb: ObserverCallback) {
    observerCallback = cb;
  }
  observe = observeSpy;
  unobserve = unobserveSpy;
  disconnect = vi.fn();
  takeRecords = () => [];
}

function fire(entries: Array<{ target: Element; isIntersecting: boolean }>) {
  observerCallback?.(
    entries as unknown as IntersectionObserverEntry[],
    {} as IntersectionObserver,
  );
}

describe('counts', () => {
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
    document.body.innerHTML = '';
    observeSpy.mockClear();
    unobserveSpy.mockClear();
    observerCallback = null;
  });

  it('进入视口后 120ms 批量合并请求同批路径并通知对应徽标', async () => {
    vi.useFakeTimers();
    vi.stubGlobal('IntersectionObserver', MockIntersectionObserver);
    document.body.innerHTML = '<div id="tree"><span id="a"></span><span id="b"></span></div>';
    const elA = document.getElementById('a')!;
    const elB = document.getElementById('b')!;
    const getCounts = vi.fn(async () => ({ counts: { A: 3, B: 5 } }));
    const counts = createCounts({ api: { getCounts } as unknown as Api });
    const cbA = vi.fn();
    const cbB = vi.fn();

    counts.observe(elA, 'A', 'tree', cbA);
    counts.observe(elB, 'B', 'tree', cbB);
    expect(observeSpy).toHaveBeenCalledTimes(2);

    fire([
      { target: elA, isIntersecting: true },
      { target: elB, isIntersecting: true },
    ]);
    expect(getCounts).not.toHaveBeenCalled();

    await vi.advanceTimersByTimeAsync(120);
    expect(getCounts).toHaveBeenCalledWith(['A', 'B']);
    expect(cbA).toHaveBeenCalledWith(3);
    expect(cbB).toHaveBeenCalledWith(5);
    expect(counts.get('A')).toBe(3);
    expect(unobserveSpy).toHaveBeenCalledTimes(2);
  });

  it('同路径已有缓存时立即回调且不再发请求', async () => {
    vi.useFakeTimers();
    vi.stubGlobal('IntersectionObserver', MockIntersectionObserver);
    document.body.innerHTML = '<div id="main"><span id="a"></span></div>';
    const elA = document.getElementById('a')!;
    const getCounts = vi.fn(async () => ({ counts: { A: 7 } }));
    const counts = createCounts({ api: { getCounts } as unknown as Api });

    counts.observe(elA, 'A', 'main', () => undefined);
    fire([{ target: elA, isIntersecting: true }]);
    await vi.advanceTimersByTimeAsync(120);

    const late = vi.fn();
    counts.observe(elA, 'A', 'main', late);
    expect(late).toHaveBeenCalledWith(7);
    expect(getCounts).toHaveBeenCalledTimes(1);
  });

  it('请求失败后允许同路径重新请求', async () => {
    vi.useFakeTimers();
    vi.stubGlobal('IntersectionObserver', MockIntersectionObserver);
    document.body.innerHTML = '<div id="tree"><span id="a"></span></div>';
    const elA = document.getElementById('a')!;
    const getCounts = vi
      .fn()
      .mockRejectedValueOnce(new Error('boom'))
      .mockResolvedValueOnce({ counts: { A: 2 } });
    const counts = createCounts({ api: { getCounts } as unknown as Api });

    counts.observe(elA, 'A', 'tree', () => undefined);
    fire([{ target: elA, isIntersecting: true }]);
    await vi.advanceTimersByTimeAsync(120);

    const cb = vi.fn();
    counts.observe(elA, 'A', 'tree', cb);
    fire([{ target: elA, isIntersecting: true }]);
    await vi.advanceTimersByTimeAsync(120);
    expect(getCounts).toHaveBeenCalledTimes(2);
    expect(cb).toHaveBeenCalledWith(2);
  });
});
