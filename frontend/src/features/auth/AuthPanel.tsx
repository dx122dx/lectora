// SPDX-License-Identifier: AGPL-3.0-only
// SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
/* 授权面板：渲染、交互与等待授权结果。 */

import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react';
import type { AuthGroup, AuthInfo } from '../../api/types';
import { useOverlay } from '../overlay/OverlayContext';
import { useAuth } from './AuthContext';
import type { AuthStore } from './authStore';

const COV_TEXT: Record<'ok' | 'no' | 'none' | 'unknown', [string, string]> = {
  ok: ['✓', '当前 token 完整覆盖该组全部权限'],
  no: ['✗', '当前 token 未完整覆盖（有权限不可用，或与否定权限冲突）'],
  none: ['—', '尚未授权：无法判定'],
  unknown: ['?', '判定不可用（token 缺「授权管理」这类 @self 权限？）'],
};

function fmtTs(ts: number | undefined): string {
  if (!ts) return '-';
  const d = new Date(ts * 1000);
  if (Number.isNaN(d.getTime())) return '-';
  const p = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
}

/* 秒 → 人话（与服务端 _fmt_ttl 同口径） */
function fmtDur(s: number | undefined): string {
  const sec = Math.round(Number(s) || 0);
  if (sec >= 86400) return (sec / 86400).toFixed(1).replace(/\.0$/, '') + ' 天';
  if (sec >= 3600) return (sec / 3600).toFixed(1).replace(/\.0$/, '') + ' 小时';
  if (sec >= 60) return Math.round(sec / 60) + ' 分钟';
  return sec + ' 秒';
}

/* 有效期徽标：无过期时间 → 绿色「永不过期」；≤3 天转警示色。
   可续期时看绝对上限：单次有效期会随自动续期不断前移。 */
function expChipNode(ts: number | undefined, cap: number): ReactNode {
  const byCap = Boolean(cap) && (!ts || cap < (ts ?? 0));
  const end = byCap ? cap : ts;
  if (!end) return <span className="ai-chip ai-exp never">永不过期</span>;
  const days = Math.round((end * 1000 - Date.now()) / 86400000);
  const label = days > 0 ? (byCap ? `最长 ${days} 日后` : `${days} 日后过期`) : '即将过期';
  return <span className={`ai-chip ai-exp${days <= 3 ? ' warn' : ''}`}>{label}</span>;
}

function renewChipNode(rn: AuthInfo['renew']): ReactNode {
  if (!rn?.allowed) return null;
  const cap = rn.max_expires_at ? '最长至 ' + fmtTs(rn.max_expires_at) : '无绝对上限';
  return (
    <span className="ai-chip ai-renew">
      可续期 · 单次 {fmtDur(rn.max_duration)} · {cap}
    </span>
  );
}

function authInfoNode(info: AuthInfo): ReactNode {
  const perms = info.permissions ?? [];
  const kind = info.kind ?? 'token';
  const name = info.name ?? '';
  const token = kind + ':' + name + ':' + '*'.repeat(24);
  const cap = info.renew?.max_expires_at ?? 0;
  const tip =
    'kind: ' +
    (info.kind ?? '-') +
    '\nname: ' +
    (info.name ?? '-') +
    '\n签发: ' +
    fmtTs(info.issued_at) +
    '\n单次过期: ' +
    fmtTs(info.expires_at) +
    (cap ? '\n最长至: ' + fmtTs(cap) : '') +
    '\n（页面会自动续期，单次过期时刻随之前移）';
  return (
    <>
      <span className="ai-chip ai-token" title={tip}>
        {token}
      </span>
      <br />
      <span className="ai-chip">{perms.length} 项权限</span>
      {expChipNode(info.expires_at, cap)}
      {renewChipNode(info.renew)}
    </>
  );
}

function coverageState(info: AuthInfo, g: AuthGroup): keyof typeof COV_TEXT {
  if (!info.authorized) return 'none';
  if (g._cover === true) return 'ok';
  if (g._cover === false) return 'no';
  return 'unknown';
}

function defaultSelection(groups: AuthGroup[]): Set<string> {
  return new Set(
    groups
      .filter((g) => g.type === 'required' || g.type === 'default')
      .map((g) => g.id),
  );
}

export function AuthPanel() {
  const { isOpen, openPanel } = useOverlay();
  const { store, setPromptHandler } = useAuth();
  const open = isOpen('auth');

  const waitRef = useRef<{ resolve: (v: boolean) => void; promise: Promise<boolean> } | null>(null);

  const settleWait = useCallback((v: boolean) => {
    const w = waitRef.current;
    waitRef.current = null;
    if (w) w.resolve(v);
  }, []);

  const openAndWait = useCallback((): Promise<boolean> => {
    openPanel('auth');
    if (waitRef.current) return waitRef.current.promise;
    let resolve!: (v: boolean) => void;
    const promise = new Promise<boolean>((r) => {
      resolve = r;
    });
    waitRef.current = { resolve, promise };
    return promise;
  }, [openPanel]);

  useEffect(() => {
    setPromptHandler(openAndWait);
    return () => setPromptHandler(null);
  }, [openAndWait, setPromptHandler]);

  useEffect(() => {
    if (!open) settleWait(false);
  }, [open, settleWait]);

  useEffect(
    () =>
      store.subscribe((kind) => {
        if (kind === 'info') void store.refreshCoverage();
      }),
    [store],
  );

  return (
    <div id="auth-panel" className={open ? 'show' : undefined}>
      {open ? <AuthPanelContent store={store} settleWait={settleWait} /> : null}
    </div>
  );
}

function AuthPanelContent({
  store,
  settleWait,
}: {
  store: AuthStore;
  settleWait: (v: boolean) => void;
}) {
  const [selected, setSelected] = useState<Set<string>>(() =>
    defaultSelection(store.groups),
  );
  const [code, setCode] = useState(() => store.genCode(store.codeLen || 6));
  const [codeShown, setCodeShown] = useState(false);
  const [msg, setMsg] = useState<{ text: string; err: boolean }>({ text: '', err: false });
  const [submitting, setSubmitting] = useState(false);
  const [renewing, setRenewing] = useState(false);
  const [revoking, setRevoking] = useState(false);

  useEffect(() => {
    let cancelled = false;
    void store.loadInfo();
    void store.loadOptionsRetry(3).then(() => {
      if (cancelled) return;
      setCode(store.codeLen > 0 ? store.genCode(store.codeLen) : '');
      setSelected(defaultSelection(store.groups));
      void store.refreshCoverage();
    });
    return () => {
      cancelled = true;
    };
  }, [store]);

  const info = store.info;
  const ok = Boolean(info.authorized);
  const canRenew = ok && Boolean(info.renew?.allowed);
  const n = Math.max(1, store.codeLen || 6);
  const codeText = codeShown ? code : '·'.repeat(n);

  async function applyAuth() {
    const ids = [...selected];
    if (!ids.length) {
      setMsg({ text: '请至少勾选一项', err: true });
      return;
    }
    setSubmitting(true);
    setCodeShown(true);
    setMsg({
      text:
        store.codeLen > 0
          ? `请在控制台输入核对码（${store.codeLen} 位）…`
          : '请在控制台确认（y/N）…',
      err: false,
    });
    const res = await store.requestAuth({ groupIds: ids, code });
    if (res.ok) {
      settleWait(true);
      location.reload();
      return;
    }
    setMsg({ text: res.error ?? '请求失败', err: true });
    setSubmitting(false);
  }

  async function revokeAuth() {
    if (!confirm('撤销当前授权？页面会刷新，需要重新申请。')) return;
    setRevoking(true);
    setMsg({ text: '正在撤销…', err: false });
    const res = await store.revoke();
    if (!res.ok) {
      setMsg({ text: res.error ?? '撤销失败', err: true });
      setRevoking(false);
      return;
    }
    settleWait(false);
    location.reload();
  }

  async function renewAuthManual() {
    setRenewing(true);
    setMsg({ text: '正在续期…', err: false });
    const renewed = await store.renew();
    setRenewing(false);
    if (renewed) {
      setMsg({ text: '已续期，过期时间已更新', err: false });
      await store.loadInfo();
    } else {
      setMsg({ text: '续期被拒（未授予续期 / 已过期 / 已达上限）', err: true });
    }
  }

  const groups = store.groups;

  return (
    <>
      <h3 className="ap-title">
        授权管理
        <span id="auth-state" className={ok ? 'ok' : 'off'}>
          {ok ? '已授权' : '未授权'}
        </span>
      </h3>
      <div id="auth-info">{ok ? authInfoNode(info) : '尚未授权'}</div>
      <div id="auth-perms">
        {groups.map((g) => {
          const req = g.type === 'required';
          const checked = req || selected.has(g.id);
          const tip = (req ? '必选\n' : '') + (g.permission ?? []).join('\n');
          const cov = coverageState(info, g);
          const pair = COV_TEXT[cov];
          return (
            <label key={g.id} className={req ? 'req' : undefined} title={tip}>
              <input
                type="checkbox"
                data-group={g.id}
                checked={checked}
                disabled={req}
                onChange={(e) => {
                  const next = new Set(selected);
                  if (e.target.checked) next.add(g.id);
                  else next.delete(g.id);
                  setSelected(next);
                }}
              />
              <span>
                <b>{g.label}</b>
              </span>
              <i className={`cov ${cov}`} data-group={g.id} title={pair[1]}>
                {pair[0]}
              </i>
            </label>
          );
        })}
      </div>
      <div id="auth-code-row" style={{ display: store.codeLen > 0 ? undefined : 'none' }}>
        <div className="acr-line">
          核对码{' '}
          <b
            id="auth-code"
            className={`${codeShown ? '' : 'masked'}${n > 10 && n <= 24 ? ' mid' : ''}${n > 24 ? ' compact' : ''}`.trim()}
          >
            {codeText}
          </b>
        </div>
        <div className="acr-tip">点击「申请授权」后显示；终端会要求输入这串数字</div>
      </div>
      <div id="auth-msg" className={msg.err ? 'error' : undefined} role="status">
        {msg.text}
      </div>
      <div className="btns">
        <button
          id="auth-renew"
          type="button"
          title={canRenew ? '' : '当前授权不可续期（未授予续期 / 已过期 / 已达上限）'}
          disabled={!canRenew || renewing}
          onClick={() => void renewAuthManual()}
        >
          立即续期
        </button>
        <button
          id="auth-revoke"
          type="button"
          title="只撤销当前浏览器这一枚 token（历史会话 token 请用前缀撤销）"
          disabled={!ok || revoking}
          onClick={() => void revokeAuth()}
        >
          撤销授权
        </button>
        <button id="auth-do" type="button" disabled={submitting} onClick={() => void applyAuth()}>
          申请授权
        </button>
      </div>
      <div className="ap-tip">授权写入本机 cookie，重启后仍有效；页面打开期间会自动续期</div>
    </>
  );
}
