// SPDX-License-Identifier: AGPL-3.0-only
// SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
/* 阅读设置面板。 */

import { useOverlay } from '../overlay/OverlayContext';
import { FS_MAX, FS_MIN, THEMES, useAppearance } from './AppearanceContext';

export function AppearancePanel() {
  const { isOpen } = useOverlay();
  const { state, setTheme, changeFs, setLh, resetFont, setWide } = useAppearance();
  const open = isOpen('appear');

  return (
    <div id="appear-panel" className={open ? 'show' : undefined}>
      <h3 className="ap-title">
        阅读设置<span>自动保存</span>
      </h3>

      <div className="ap-row">
        <span className="ap-label">主题</span>
        <div id="ap-themes" className="ap-themes">
          {THEMES.map((t) => (
            <button
              key={t.id}
              className={`ap-sw${t.id === state.theme ? ' on' : ''}`}
              data-theme-id={t.id}
              title={t.name}
              type="button"
              style={{
                background: `linear-gradient(135deg, ${t.a} 0 50%, ${t.b} 50% 100%)`,
              }}
              onClick={() => setTheme(t.id)}
            />
          ))}
        </div>
      </div>

      <div className="ap-row">
        <span className="ap-label">字号</span>
        <button
          className="ap-btn"
          id="ap-fs-dec"
          title="减小字号"
          type="button"
          disabled={state.fs <= FS_MIN}
          onClick={() => changeFs(-1)}
        >
          A−
        </button>
        <span className="ap-val" id="ap-fs-val">
          {state.fs}
        </span>
        <button
          className="ap-btn"
          id="ap-fs-inc"
          title="增大字号"
          type="button"
          disabled={state.fs >= FS_MAX}
          onClick={() => changeFs(1)}
        >
          A+
        </button>
        <button
          className="ap-btn ap-reset"
          id="ap-fs-reset"
          title="恢复默认"
          type="button"
          onClick={resetFont}
        >
          重置
        </button>
      </div>

      <div className="ap-row">
        <span className="ap-label">行距</span>
        <input
          type="range"
          id="ap-lh"
          min="1.2"
          max="2.6"
          step="0.1"
          value={state.lh}
          onChange={(e) => setLh(Number.parseFloat(e.target.value))}
        />
        <span className="ap-val" id="ap-lh-val">
          {state.lh.toFixed(1)}
        </span>
      </div>

      <div className="ap-row">
        <span className="ap-label">版式</span>
        <button
          className={`ap-btn ap-wide${state.wide ? '' : ' on'}`}
          id="ap-wide-off"
          title="正文居中（默认）"
          type="button"
          onClick={() => setWide(false)}
        >
          居中
        </button>
        <button
          className={`ap-btn ap-wide${state.wide ? ' on' : ''}`}
          id="ap-wide-on"
          title="正文占满宽度"
          type="button"
          onClick={() => setWide(true)}
        >
          全宽
        </button>
      </div>

      <div className="ap-tip">设置仅保存在本机浏览器</div>
    </div>
  );
}
