import { beforeEach, describe, expect, it } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { OverlayProvider, useOverlay } from '../overlay/OverlayContext';
import { AppearanceProvider, APPEARANCE_KEY, loadAppearance, useAppearance } from './AppearanceContext';
import { AppearancePanel } from './AppearancePanel';

function Trigger() {
  const { togglePanel } = useOverlay();
  return (
    <button id="btn-appear" type="button" onClick={() => togglePanel('appear')}>
      Aa
    </button>
  );
}

function ResetShortcut() {
  const { resetFont } = useAppearance();
  return (
    <button type="button" onClick={resetFont}>
      internal-reset
    </button>
  );
}

function setup() {
  return render(
    <OverlayProvider>
      <AppearanceProvider>
        <Trigger />
        <AppearancePanel />
        <ResetShortcut />
      </AppearanceProvider>
    </OverlayProvider>,
  );
}

describe('appearance', () => {
  beforeEach(() => {
    localStorage.clear();
    document.documentElement.removeAttribute('data-theme');
    document.documentElement.removeAttribute('style');
    document.body.className = '';
  });

  it('读取已保存配置并夹紧越界值', () => {
    localStorage.setItem(
      APPEARANCE_KEY,
      JSON.stringify({ theme: 'bogus', fs: 999, lh: 0, wide: 1 }),
    );
    expect(loadAppearance()).toEqual({ theme: 'default', fs: 32, lh: 1.2, wide: true });
  });

  it('打开面板后切换主题、字号、行距与版式并写入本地存储', () => {
    setup();
    fireEvent.click(screen.getByText('Aa'));

    fireEvent.click(screen.getByTitle('暗黑'));
    expect(document.documentElement).toHaveAttribute('data-theme', 'dark');

    fireEvent.click(screen.getByTitle('增大字号'));
    expect(document.documentElement.style.getPropertyValue('--reader-fs')).toBe('17px');

    fireEvent.change(document.getElementById('ap-lh')!, { target: { value: '2.2' } });
    expect(document.getElementById('ap-lh-val')?.textContent).toBe('2.2');
    expect(document.documentElement.style.getPropertyValue('--reader-lh')).toBe('2.2');

    fireEvent.click(screen.getByTitle('正文占满宽度'));
    expect(document.body).toHaveClass('wide');

    const saved = JSON.parse(localStorage.getItem(APPEARANCE_KEY) ?? '{}');
    expect(saved).toEqual({ theme: 'dark', fs: 17, lh: 2.2, wide: true });
  });

  it('接收另一文档广播的 storage 事件同步主题与字号', async () => {
    setup();
    const next = { theme: 'green', fs: 20, lh: 2, wide: false };
    window.dispatchEvent(
      new StorageEvent('storage', {
        key: APPEARANCE_KEY,
        newValue: JSON.stringify(next),
      }),
    );
    await waitFor(() =>
      expect(document.documentElement).toHaveAttribute('data-theme', 'green'),
    );
    expect(document.documentElement.style.getPropertyValue('--reader-fs')).toBe('20px');
    expect(document.documentElement.style.getPropertyValue('--reader-lh')).toBe('2');
    expect(document.body).not.toHaveClass('wide');
  });

  it('快捷键调整字号并重置默认值', () => {
    setup();
    fireEvent.keyDown(document, { key: '=', ctrlKey: true });
    expect(document.documentElement.style.getPropertyValue('--reader-fs')).toBe('17px');
    fireEvent.keyDown(document, { key: '-', ctrlKey: true });
    expect(document.documentElement.style.getPropertyValue('--reader-fs')).toBe('16px');
    fireEvent.click(screen.getByText('internal-reset'));
    expect(document.getElementById('ap-fs-val')?.textContent).toBe('16');
  });
});
