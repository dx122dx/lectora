// SPDX-License-Identifier: AGPL-3.0-only
// SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
/* 阅读页：侧栏目录树 + 主区（章节 / 目录 / 搜索）与页面级事件协调。 */

import {
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type MouseEvent as ReactMouseEvent,
} from 'react';
import type { ChapterData, Crumb, SearchHit, TreeNode } from '../../api/types';
import { isAbortError } from '../../kernel/view';
import { sleep } from '../../kernel/task';
import { useServices } from '../../services/ServicesContext';
import { useAppearance } from '../appearance/AppearanceContext';
import { CountBadge } from './CountBadge';
import { StreamList } from './StreamList';
import { TagBadges } from './tags';
import { Tree, useRevealHandler, type TreeReveal } from './Tree';
import { useNodeStream, useSearchStream } from './hooks';

const SIDE_HIDE_AT = 110;

type ReadView =
  | { kind: 'empty'; text: string }
  | { kind: 'message'; text: string }
  | { kind: 'chapter'; path: string; data: ChapterData; loadError: string | null }
  | { kind: 'dir'; path: string; data: ChapterData }
  | { kind: 'search'; q: string };

function crumbEntries(chain: Crumb[] | undefined): Array<{ path: string; title: string }> {
  const items: Array<{ path: string; title: string }> = [];
  let path = '';
  const list = chain ?? [];
  for (let i = 0; i < list.length; i += 1) {
    const c = list[i] ?? {};
    const title = c.title || c.name || '';
    if (!title) continue;
    if (i > 0 && c.name) path = path ? path + '/' + c.name : c.name;
    items.push({ path, title });
  }
  return items;
}

function CrumbLine({ chain }: { chain: Crumb[] | undefined }) {
  const items = crumbEntries(chain);
  return (
    <>
      {items.map((it, idx) => (
        <span key={`${it.path}-${idx}`}>
          {idx > 0 ? ' · ' : ''}
          <a href="#" className="crumb-link" data-crumb-path={it.path}>
            {it.title}
          </a>
        </span>
      ))}
    </>
  );
}

function dirItemRow(c: TreeNode) {
  const path = c.path ?? '';
  const meta =
    c.kind === 'dir' ? (
      c.n ? (
        <span className="di-meta">{c.n} 篇</span>
      ) : (
        <CountBadge path={path} root="main" initial={c.n} format="dir" />
      )
    ) : null;
  return (
    <div className="dir-item" data-path={path} data-kind={c.kind ?? ''}>
      <span className="b2">{c.name ?? ''}</span>
      <span className="di-title" title={c.title ?? ''}>
        {c.title ?? ''}
      </span>
      <TagBadges meta={c.meta} />
      {meta}
    </div>
  );
}

function searchItemRow(c: SearchHit) {
  const crumb = (c.chain ?? [])
    .slice(0, -1)
    .map((x) => x.title || x.name || '')
    .filter(Boolean)
    .join(' · ');
  return (
    <div className="dir-item" data-path={c.path ?? ''} data-kind="md">
      <span className="di-crumb" title={crumb}>
        {crumb}
      </span>
      <span className="di-title" title={c.title ?? ''}>
        {c.title ?? ''}
      </span>
      <TagBadges meta={c.meta} />
    </div>
  );
}

function DirView({ path, data }: { path: string; data: ChapterData }) {
  const { dataStream } = useServices();
  const state = useNodeStream(path, true);
  const totalShown = state.head || state.total ? `· 共 ${state.total} 项` : null;
  return (
    <>
      <div className="ch-crumb">
        <CrumbLine chain={data.chain} />
      </div>
      <div className="ch-head">
        <h1>{data.title ?? ''}</h1>
        <div className="ch-meta">
          <span>{data.description ?? ''}</span>
          <span className="dir-total">{totalShown}</span>
        </div>
      </div>
      {data.html ? (
        <div className="ch-body dir-index" dangerouslySetInnerHTML={{ __html: data.html }} />
      ) : null}
      <div className="dir-list">
        <div className="dir-list-head">子项目</div>
        <div className="dir-items">
          <StreamList
            state={state}
            dataStream={dataStream}
            root="main"
            rowKey={(item, idx) => item.path ?? String(idx)}
            row={(item) => dirItemRow(item)}
          />
        </div>
      </div>
    </>
  );
}

function SearchView({ q }: { q: string }) {
  const { dataStream } = useServices();
  const state = useSearchStream(q, true);
  const totalText =
    typeof state.total === 'number' && state.total > 0
      ? `共 ${state.total} 条结果`
      : state.done
        ? '无匹配结果'
        : `搜索中… 已 ${state.items.length} 条`;
  return (
    <>
      <div className="ch-crumb">
        搜索：<b>{q}</b> · <span id="search-total">{totalText}</span>
      </div>
      <div className="dir-list">
        <div className="dir-list-head">结果</div>
        <div className="dir-items">
          <StreamList
            state={state}
            dataStream={dataStream}
            root="main"
            rowKey={(item, idx) => item.path ?? String(idx)}
            row={(item) => searchItemRow(item)}
          />
        </div>
      </div>
    </>
  );
}

export function ReaderPage() {
  const { api, dataStream } = useServices();
  const { closeSideIfNarrow } = useAppearance();

  const [view, setView] = useState<ReadView>({
    kind: 'empty',
    text: '从左侧选择章节开始阅读',
  });
  const [loading, setLoading] = useState(false);
  const [loadingText, setLoadingText] = useState('');
  const [selected, setSelected] = useState<{ path: string | null; kind: string | null }>({
    path: null,
    kind: null,
  });
  const [expanded, setExpanded] = useState<Set<string>>(() => new Set(['']));
  const [reveal, setReveal] = useState<TreeReveal | null>(null);

  const seqRef = useRef(0);
  const revealSeqRef = useRef(0);
  const pageSignalRef = useRef<AbortSignal | null>(null);
  const searchRef = useRef<HTMLInputElement>(null);
  const mainRef = useRef<HTMLDivElement>(null);
  const readerRef = useRef<HTMLDivElement>(null);
  const sideRef = useRef<HTMLDivElement>(null);
  const onRevealRendered = useRevealHandler();

  const [sideWidth, setSideWidth] = useState<number | null>(null);
  const [dragging, setDragging] = useState(false);
  const [willHide, setWillHide] = useState(false);
  const draggingRef = useRef(false);
  const lastW = useRef(340);

  useLayoutEffect(() => {
    document.body.dataset.page = 'reader';
  }, []);

  useEffect(() => {
    const ac = new AbortController();
    pageSignalRef.current = ac.signal;
    return () => {
      ac.abort();
      pageSignalRef.current = null;
      seqRef.current += 1;
    };
  }, []);

  useEffect(() => {
    const onMove = (e: MouseEvent) => {
      if (!draggingRef.current) return;
      const w = Math.max(0, Math.min(640, e.clientX));
      setSideWidth(w);
      setWillHide(w < SIDE_HIDE_AT);
    };
    const onUp = () => {
      if (!draggingRef.current) return;
      draggingRef.current = false;
      setDragging(false);
      document.body.style.cursor = '';
      document.body.style.userSelect = '';
      const w = sideRef.current?.offsetWidth || lastW.current;
      setWillHide(false);
      if (w < SIDE_HIDE_AT) {
        setSideWidth(lastW.current);
        document.body.classList.add('side-hidden');
      } else {
        lastW.current = w;
      }
    };
    document.addEventListener('mousemove', onMove);
    document.addEventListener('mouseup', onUp);
    return () => {
      document.removeEventListener('mousemove', onMove);
      document.removeEventListener('mouseup', onUp);
    };
  }, []);

  useEffect(() => {
    const mq = window.matchMedia('(max-width:900px)');
    const sync = () => {
      if (mq.matches) document.body.classList.add('side-hidden');
      else document.body.classList.remove('side-hidden');
    };
    sync();
    if (mq.addEventListener) mq.addEventListener('change', sync);
    else mq.addListener?.(sync);
    return () => {
      if (mq.removeEventListener) mq.removeEventListener('change', sync);
      else mq.removeListener?.(sync);
    };
  }, []);

  useEffect(() => {
    if (view.kind !== 'chapter') return;
    const rd = readerRef.current;
    if (!rd) return;
    const imgs = rd.querySelectorAll<HTMLImageElement>('.ch-body img');
    const cleanups: Array<() => void> = [];
    imgs.forEach((im) => {
      const onErr = () => {
        const sp = document.createElement('span');
        sp.className = 'img-missing';
        sp.textContent = '🖼 图片加载失败';
        im.replaceWith(sp);
      };
      im.addEventListener('error', onErr, { once: true });
      cleanups.push(() => im.removeEventListener('error', onErr));
    });
    return () => cleanups.forEach((fn) => fn());
  }, [view]);

  function revealNode(path: string, kind: string) {
    setSelected({ path, kind });
    revealSeqRef.current += 1;
    setReveal({ path, seq: revealSeqRef.current });
  }

  function resetScroll() {
    if (mainRef.current) mainRef.current.scrollTop = 0;
  }

  async function waitLoadDone(path: string, currentSeq: number) {
    const signal = pageSignalRef.current ?? undefined;
    for (;;) {
      if (currentSeq !== seqRef.current) return;
      try {
        const s = await api.getPlaceholder(path, { signal });
        if (s.state !== 'running') return;
        const msg = s.message || s.phase || '处理中…';
        const prog = s.total && s.total > 0 ? `  ${s.done}/${s.total}` : '';
        if (currentSeq === seqRef.current) {
          setLoadingText(`正在加载：${msg}${prog}`);
        }
      } catch {
        return;
      }
      try {
        await sleep(400, signal);
      } catch {
        return;
      }
    }
  }

  async function openChapter(path: string) {
    const currentSeq = ++seqRef.current;
    const signal = pageSignalRef.current ?? undefined;
    setLoading(true);
    setLoadingText('正在加载章节…');

    let stopPoll = false;
    void (async () => {
      while (!stopPoll && currentSeq === seqRef.current && !(signal?.aborted ?? false)) {
        try {
          const s = await api.getPlaceholder(path, { signal });
          if (stopPoll || currentSeq !== seqRef.current) return;
          if (s.state === 'running') {
            const msg = s.message || s.phase || '';
            const prog = s.total && s.total > 0 ? `  ${s.done}/${s.total}` : '';
            if (currentSeq === seqRef.current) {
              setLoadingText(`正在加载：${msg || '处理中…'}${prog}`);
            }
          }
        } catch (e) {
          if (isAbortError(e)) return;
        }
        try {
          await sleep(400, signal);
        } catch {
          return;
        }
      }
    })();

    try {
      let res = await api.getChapter(path, { signal });
      stopPoll = true;
      if (currentSeq !== seqRef.current) return;
      if (!res.ok) {
        setLoading(false);
        setView({ kind: 'message', text: `章节加载失败（${res.status}）` });
        return;
      }
      let c = res.chapter ?? {};
      if (currentSeq !== seqRef.current) return;

      while (c.state === 'loading') {
        await waitLoadDone(path, currentSeq);
        if (currentSeq !== seqRef.current) return;
        res = await api.getChapter(path, { signal });
        if (currentSeq !== seqRef.current) return;
        if (!res.ok) {
          setLoading(false);
          setView({ kind: 'message', text: `章节加载失败（${res.status}）` });
          return;
        }
        c = res.chapter ?? {};
        if (currentSeq !== seqRef.current) return;
      }

      let loadError: string | null = null;
      try {
        const s = await api.getPlaceholder(path, { signal });
        if (s.state === 'error') loadError = s.error || s.message || '加载失败';
      } catch (e) {
        if (isAbortError(e)) return;
      }

      setLoading(false);
      if (c.is_dir) {
        setView({ kind: 'dir', path, data: c });
        resetScroll();
        closeSideIfNarrow();
        revealNode(path, 'dir');
        return;
      }
      setView({ kind: 'chapter', path, data: c, loadError });
      resetScroll();
      closeSideIfNarrow();
      revealNode(path, 'md');
    } catch (err) {
      stopPoll = true;
      if (isAbortError(err)) return;
      if (currentSeq === seqRef.current) {
        setLoading(false);
        const msg = err instanceof Error ? err.message : String(err);
        setView({ kind: 'message', text: `加载失败：${msg}` });
      }
    }
  }

  async function openDir(path: string) {
    const currentSeq = ++seqRef.current;
    const signal = pageSignalRef.current ?? undefined;
    setLoading(true);
    setLoadingText('正在加载目录…');
    try {
      let res = await api.getChapter(path, { signal });
      if (currentSeq !== seqRef.current) return;
      if (!res.ok) {
        setLoading(false);
        setView({ kind: 'message', text: res.error || '目录加载失败' });
        return;
      }
      let c = res.chapter ?? {};
      if (currentSeq !== seqRef.current) return;
      while (c.state === 'loading') {
        await waitLoadDone(path, currentSeq);
        if (currentSeq !== seqRef.current) return;
        res = await api.getChapter(path, { signal });
        if (currentSeq !== seqRef.current) return;
        if (!res.ok) {
          setLoading(false);
          setView({ kind: 'message', text: res.error || '目录加载失败' });
          return;
        }
        c = res.chapter ?? {};
        if (currentSeq !== seqRef.current) return;
      }
      setLoading(false);
      setView({ kind: 'dir', path, data: c });
      resetScroll();
      closeSideIfNarrow();
      revealNode(path, 'dir');
    } catch (err) {
      if (isAbortError(err)) return;
      if (currentSeq === seqRef.current) {
        setLoading(false);
        const msg = err instanceof Error ? err.message : String(err);
        setView({ kind: 'message', text: `加载失败：${msg}` });
      }
    }
  }

  async function doSearch() {
    const q = searchRef.current?.value.trim() ?? '';
    if (!q) return;
    const currentSeq = ++seqRef.current;
    const signal = pageSignalRef.current ?? undefined;
    setLoading(true);
    setLoadingText('正在搜索…');
    const key = 'search:' + q;
    dataStream.ensureSearchStream(q);
    const ready = await dataStream.waitUntil<SearchHit>(
      key,
      (st) => Boolean(st.head || st.error || st.done),
      signal,
    );
    if (currentSeq !== seqRef.current) return;
    if (!ready) return;
    const st = dataStream.peek<SearchHit>(key);
    setLoading(false);
    if (!st || st.error || !st.head) {
      setView({ kind: 'message', text: `搜索失败：${st?.error || '未知错误'}` });
      return;
    }
    setView({ kind: 'search', q });
    resetScroll();
  }

  function onMainClick(e: ReactMouseEvent<HTMLDivElement>) {
    const target = e.target as Element;
    const crumb = target.closest('.crumb-link');
    if (crumb) {
      e.preventDefault();
      const p = (crumb as HTMLElement).dataset.crumbPath || '';
      void openDir(p);
      return;
    }
    const vfsLink = target.closest('a[data-vfs-path]');
    if (vfsLink) {
      e.preventDefault();
      const el = vfsLink as HTMLElement;
      const p = el.dataset.vfsPath || '';
      const k = el.dataset.vfsKind;
      if (k === 'dir') void openDir(p);
      else void openChapter(p);
      return;
    }
    const item = target.closest('.dir-item');
    if (item) {
      const el = item as HTMLElement;
      const p = el.dataset.path || '';
      if (el.dataset.kind === 'dir') void openDir(p);
      else void openChapter(p);
    }
  }

  function onResizerDown(e: ReactMouseEvent<HTMLDivElement>) {
    draggingRef.current = true;
    setDragging(true);
    document.body.style.cursor = 'col-resize';
    document.body.style.userSelect = 'none';
    e.preventDefault();
  }

  function expandAll() {
    setExpanded((prev) => {
      if (prev.has('')) return prev;
      const next = new Set(prev);
      next.add('');
      return next;
    });
  }

  function collapseAll() {
    setExpanded(new Set());
  }

  function onSearchKeyDown(e: React.KeyboardEvent<HTMLInputElement>) {
    if (e.key === 'Enter') {
      e.preventDefault();
      void doSearch();
    } else if (e.key === 'Escape') {
      e.currentTarget.value = '';
      e.currentTarget.blur();
    }
  }

  return (
    <>
      <div id="search-dock">
        <div id="search-handle">搜索</div>
        <div id="search-box">
          <input
            id="search-input"
            ref={searchRef}
            type="text"
            placeholder="按标题搜索，回车"
            onKeyDown={onSearchKeyDown}
          />
        </div>
      </div>

      <div id="app">
        <div
          id="side"
          ref={sideRef}
          style={sideWidth === null ? undefined : { width: `${sideWidth}px` }}
          className={willHide ? 'will-hide' : undefined}
        >
          <div id="toolbar" title="向左拖窄可自动隐藏">
            <button id="btn-expand-all" title="展开第一层" type="button" onClick={expandAll}>
              全部展开
            </button>
            <button id="btn-collapse-all" type="button" onClick={collapseAll}>
              全部折叠
            </button>
          </div>
          <div id="tree">
            <Tree
              selected={selected}
              setSelected={setSelected}
              expanded={expanded}
              setExpanded={setExpanded}
              onOpenDir={(p) => void openDir(p)}
              onOpenChapter={(p) => void openChapter(p)}
              reveal={reveal}
              onRevealRendered={onRevealRendered}
            />
          </div>
        </div>
        <div
          id="side-resizer"
          title="拖动调整宽度"
          className={dragging ? 'dragging' : undefined}
          onMouseDown={onResizerDown}
        />
        <div id="main" ref={mainRef} onClick={onMainClick}>
          <div id="reader" ref={readerRef} className={loading ? 'loading' : undefined}>
            {loading ? <div className="loading-bar">{loadingText}</div> : null}
            {view.kind === 'empty' || view.kind === 'message' ? (
              <div className="empty">{view.text}</div>
            ) : view.kind === 'dir' ? (
              <DirView path={view.path} data={view.data} />
            ) : view.kind === 'search' ? (
              <SearchView q={view.q} />
            ) : (
              <ChapterView
                view={view}
                onOpenChapter={(p) => void openChapter(p)}
              />
            )}
          </div>
        </div>
      </div>
      <div
        id="side-mask"
        onClick={() => document.body.classList.add('side-hidden')}
      />
      <button
        id="btn-side-show"
        type="button"
        onClick={() => document.body.classList.remove('side-hidden')}
      >
        ▶ 目录
      </button>
    </>
  );
}

function ChapterView({
  view,
  onOpenChapter,
}: {
  view: Extract<ReadView, { kind: 'chapter' }>;
  onOpenChapter: (path: string) => void;
}) {
  const c = view.data;
  const prev = c.prev;
  const next = c.next;
  return (
    <>
      {view.loadError ? (
        <div className="load-error-banner">
          <b>⚠ 延迟加载失败</b>
          <span>{view.loadError}</span>
          <button id="btn-retry-load" type="button" onClick={() => onOpenChapter(view.path)}>
            重试
          </button>
        </div>
      ) : null}
      <div className="ch-crumb">
        <CrumbLine chain={c.chain} />
      </div>
      <div className="ch-head">
        <h1>{c.title ?? ''}</h1>
        <div className="ch-meta">
          <span className="badge-big">{c.name ?? ''}</span>
          <span>{c.author || '佚名'}</span>
          <span>
            · 第 {c.index}/{c.total} 篇
          </span>
        </div>
      </div>
      <div className="ch-body" dangerouslySetInnerHTML={{ __html: c.html ?? '' }} />
      <div className="ch-nav">
        <span>
          {prev ? (
            <a
              className="nav-btn"
              href="#"
              data-nav={prev}
              onClick={(e) => {
                e.preventDefault();
                onOpenChapter(prev);
              }}
            >
              ← 上一章
            </a>
          ) : (
            <span className="nav-btn disabled">← 无</span>
          )}
        </span>
        <span>
          {next ? (
            <a
              className="nav-btn"
              href="#"
              data-nav={next}
              onClick={(e) => {
                e.preventDefault();
                onOpenChapter(next);
              }}
            >
              下一章 →
            </a>
          ) : (
            <span className="nav-btn disabled">无 →</span>
          )}
        </span>
      </div>
    </>
  );
}
