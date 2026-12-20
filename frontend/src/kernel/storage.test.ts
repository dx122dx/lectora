import { afterEach, describe, expect, it, vi } from 'vitest';
import { readJson, writeJson } from './storage';

describe('storage', () => {
  afterEach(() => localStorage.clear());

  it('读写 JSON 并保留默认值回退', () => {
    writeJson('k', { a: 1 });
    expect(readJson('k', { a: 0 })).toEqual({ a: 1 });
    expect(readJson('missing', { b: 2 })).toEqual({ b: 2 });
  });

  it('损坏内容按默认值回退', () => {
    localStorage.setItem('bad', '{broken');
    expect(readJson('bad', { fallback: true })).toEqual({ fallback: true });
  });

  it('存储抛错时静默吞掉', () => {
    const spy = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('denied');
    });
    expect(() => writeJson('k', 1)).not.toThrow();
    spy.mockRestore();
  });
});
