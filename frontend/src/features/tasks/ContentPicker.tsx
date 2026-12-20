// SPDX-License-Identifier: AGPL-3.0-only
// SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
/* 内容目标选择器：流式收齐目录项，按需分批渲染，避免大目录阻塞。 */

import { useCallback, useEffect, useRef, useState, type ChangeEvent } from 'react';
import type { ContentTarget, StreamHead, TreeNode } from '../../api/types';
import { isAbortError } from '../../kernel/view';
import { useServices } from '../../services/ServicesContext';

const INITIAL_CHILDREN = 100;
const MORE_CHILDREN = 100;

interface PickerNodeData {
  path: string;
  kind: 'dir' | 'md';
  title: string;
  name: string;
  label: string;
  depth: number;
  expanded: boolean;
  loading: boolean;
  loaded: boolean;
  error: string;
  children: string[];
  rendered: number;
  lastTotal: number;
  visibleMore: boolean;
}

type NodesMap = Record<string, PickerNodeData>;

interface SelectedTarget {
  path: string;
  kind: 'dir' | 'md';
  label: string;
}

export interface PickerSession {
  id: number;
  initial: ContentTarget[];
  signal?: AbortSignal;
}

export interface ContentPickerProps {
  session: PickerSession | null;
  onClose: (value: ContentTarget[] | null) => void;
}

function makeNode(
  item: TreeNode,
  depth: number,
): PickerNodeData {
  const path = String(item.path ?? '');
  const kind = item.kind === 'dir' ? 'dir' : 'md';
  const title = String(item.title || '');
  const name = String(item.name || '');
  return {
    path,
    kind,
    title,
    name,
    label: title || name || path || '根目录',
    depth,
    expanded: false,
    loading: false,
    loaded: false,
    error: '',
    children: [],
    rendered: 0,
    lastTotal: 0,
    visibleMore: false,
  };
}

function rootNode(): PickerNodeData {
  return {
    path: '',
    kind: 'dir',
    title: '根目录',
    name: '',
    label: '根目录',
    depth: 0,
    expanded: true,
    loading: false,
    loaded: false,
    error: '',
    children: [],
    rendered: 0,
    lastTotal: 0,
    visibleMore: false,
  };
}

export function ContentPicker({ session, onClose }: ContentPickerProps) {
  if (!session) {
    return <div id="content-picker" className="tp-picker-mask" hidden />;
  }
  return (
    <div
      id="content-picker"
      className="tp-picker-mask"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose(null);
      }}
    >
      <PickerDialog key={session.id} session={session} onClose={onClose} />
    </div>
  );
}

function PickerDialog({
  session,
  onClose,
}: {
  session: PickerSession;
  onClose: (value: ContentTarget[] | null) => void;
}) {
  const { api } = useServices();
  const [nodes, setNodes] = useState<NodesMap>(() => ({ '': rootNode() }));
  const controllerRef = useRef<AbortController | null>(null);
  const [selected, setSelected] = useState<SelectedTarget[]>(() =>
    (session.initial ?? []).map((x) => ({
      path: typeof x.path === 'string' ? x.path : '',
      kind: x.kind === 'dir' ? 'dir' : 'md',
      label: x.path || '根目录',
    })),
  );

  function updateNode(path: string, updater: (n: PickerNodeData) => PickerNodeData) {
    setNodes((prev) => {
      const cur = prev[path];
      if (!cur) return prev;
      const next = updater(cur);
      if (next === cur) return prev;
      return { ...prev, [path]: next };
    });
  }

  async function loadChildren(path: string, depth: number) {
    const ac = controllerRef.current;
    if (!ac || ac.signal.aborted) return;
    updateNode(path, (n) => ({
      ...n,
      loading: true,
      error: '',
      children: [],
      rendered: 0,
      lastTotal: 0,
    }));
    try {
      await api.openChildrenRows(
        path,
        0,
        {
          onHead: (h: StreamHead) => {
            if (!path && h.root) {
              const title = String(h.root.title || '');
              const name = String(h.root.name || '');
              const label = title || name || '根目录';
              updateNode('', (n) => ({ ...n, title, name, label }));
            }
          },
          onItem: (item: TreeNode) => {
            const itemPath = String(item.path ?? '');
            if (!itemPath) return;
            setNodes((prev) => {
              const parent = prev[path];
              if (!parent || prev[itemPath]) return prev;
              const child = makeNode(item, Math.max(depth, parent.depth) + 1);
              const children = [...parent.children, itemPath];
              const count = children.length;
              let rendered = parent.rendered;
              let lastTotal = parent.lastTotal;
              if (count <= INITIAL_CHILDREN) {
                rendered = count;
                lastTotal = count;
              } else if (parent.visibleMore && count - parent.rendered >= MORE_CHILDREN) {
                rendered = Math.min(count, parent.rendered + MORE_CHILDREN);
                lastTotal = count;
              } else if (count - parent.lastTotal >= MORE_CHILDREN) {
                lastTotal = count;
              }
              return {
                ...prev,
                [itemPath]: child,
                [path]: { ...parent, children, rendered, lastTotal },
              };
            });
          },
        },
        { signal: ac.signal },
      );
      if (ac.signal.aborted) return;
      updateNode(path, (n) => {
        let rendered = n.rendered;
        if (n.visibleMore) {
          rendered = Math.min(n.children.length, n.rendered + MORE_CHILDREN);
        }
        return { ...n, loading: false, loaded: true, rendered };
      });
    } catch (err) {
      if (ac.signal.aborted || isAbortError(err)) return;
      const message = err instanceof Error ? err.message : String(err);
      updateNode(path, (n) => ({ ...n, loading: false, error: message }));
    }
  }

  const loadChildrenRef = useRef(loadChildren);
  useEffect(() => {
    loadChildrenRef.current = loadChildren;
  });

  useEffect(() => {
    const ac = new AbortController();
    controllerRef.current = ac;
    void loadChildrenRef.current('', 0);
    return () => {
      ac.abort();
      controllerRef.current = null;
    };
  }, []);

  useEffect(() => {
    const sig = session.signal;
    if (!sig) return;
    if (sig.aborted) {
      onClose(null);
      return;
    }
    const onAbort = () => onClose(null);
    sig.addEventListener('abort', onAbort, { once: true });
    return () => sig.removeEventListener('abort', onAbort);
  }, [session.signal, onClose]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose(null);
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [onClose]);

  function toggleNode(path: string) {
    const node = nodes[path];
    if (!node || node.kind !== 'dir') return;
    const expanding = !node.expanded;
    updateNode(path, (n) => ({
      ...n,
      expanded: expanding,
      visibleMore: expanding ? n.visibleMore : false,
    }));
    if (!expanding) return;
    if (!node.loaded && !node.loading) {
      void loadChildren(path, node.depth);
    } else if (node.loaded && node.children.length > node.rendered) {
      updateNode(path, (n) => ({
        ...n,
        rendered: Math.min(n.children.length, n.rendered + MORE_CHILDREN),
      }));
    }
  }

  const handleMore = useCallback((path: string, isIntersecting: boolean) => {
    setNodes((prev) => {
      const n = prev[path];
      if (!n) return prev;
      if (!isIntersecting) {
        if (!n.visibleMore) return prev;
        return { ...prev, [path]: { ...n, visibleMore: false } };
      }
      if (n.error) return { ...prev, [path]: { ...n, visibleMore: true } };
      let rendered = n.rendered;
      if (n.children.length > n.rendered) {
        rendered = Math.min(n.children.length, n.rendered + MORE_CHILDREN);
      }
      return { ...prev, [path]: { ...n, visibleMore: true, rendered } };
    });
  }, []);

  function onToggleSelect(path: string, kind: 'dir' | 'md', checked: boolean) {
    setSelected((prev) => {
      const exists = prev.some((x) => x.path === path && x.kind === kind);
      if (checked) {
        if (exists) return prev;
        const node = nodes[path];
        return [...prev, { path, kind, label: node?.label || path || '根目录' }];
      }
      return prev.filter((x) => !(x.path === path && x.kind === kind));
    });
  }

  function removeSelected(index: number) {
    setSelected((prev) => prev.filter((_, i) => i !== index));
  }

  return (
    <div className="tp-picker" role="dialog" aria-modal="true" aria-labelledby="picker-title">
      <div className="tp-picker-head">
        <h3 id="picker-title">选择导出目标</h3>
        <button
          id="picker-close"
          className="tp-icon-btn"
          type="button"
          title="关闭"
          onClick={() => onClose(null)}
        >
          ×
        </button>
      </div>
      <div id="picker-selected" className="tp-picker-selected">
        {selected.length ? (
          selected.map((x, i) => (
            <span className="pk-chip" key={`${x.path}-${x.kind}-${i}`}>
              <span className="pk-chip-text" title={x.path || '根目录'}>
                {x.label || x.path || '根目录'}
              </span>
              <button
                type="button"
                className="pk-chip-x"
                data-picker-remove={i}
                aria-label="移除"
                onClick={() => removeSelected(i)}
              >
                ×
              </button>
            </span>
          ))
        ) : (
          <span className="tp-hint">未选择目标</span>
        )}
      </div>
      <div id="picker-list" className="tp-picker-list">
        {nodes[''] ? (
          <PickerNodeView
            path=""
            nodes={nodes}
            selected={selected}
            toggleNode={toggleNode}
            onToggleSelect={onToggleSelect}
            onMore={handleMore}
          />
        ) : null}
      </div>
      <div className="tp-picker-foot">
        <span className="tp-hint">勾选目录（导出整目录）或章节</span>
        <div className="tp-picker-actions">
          <button
            id="picker-clear"
            className="tp-btn"
            type="button"
            onClick={() => setSelected([])}
          >
            清空
          </button>
          <button
            id="picker-cancel"
            className="tp-btn"
            type="button"
            onClick={() => onClose(null)}
          >
            取消
          </button>
          <button
            id="picker-ok"
            className="tp-btn primary"
            type="button"
            onClick={() => onClose(selected.map((x) => ({ path: x.path, kind: x.kind })))}
          >
            确定
          </button>
        </div>
      </div>
    </div>
  );
}

function PickerNodeView({
  path,
  nodes,
  selected,
  toggleNode,
  onToggleSelect,
  onMore,
}: {
  path: string;
  nodes: NodesMap;
  selected: SelectedTarget[];
  toggleNode: (path: string) => void;
  onToggleSelect: (path: string, kind: 'dir' | 'md', checked: boolean) => void;
  onMore: (path: string, isIntersecting: boolean) => void;
}) {
  const node = nodes[path];
  if (!node) return null;
  const isDir = node.kind === 'dir';
  const isSelected = selected.some((x) => x.path === node.path && x.kind === node.kind);
  const children = node.children.slice(0, node.rendered);

  return (
    <div className="pk-node" data-pk-path={node.path}>
      <div className="pk-row" style={{ paddingLeft: `${8 + node.depth * 18}px` }}>
        {isDir ? (
          <button
            type="button"
            className="pk-twist"
            data-picker-toggle={node.path}
            aria-label="展开或折叠"
            onClick={() => toggleNode(node.path)}
          >
            {node.expanded ? '▾' : '▸'}
          </button>
        ) : (
          <span className="pk-twist leaf" />
        )}
        <label className="pk-check">
          <input
            type="checkbox"
            data-picker-select="1"
            data-path={node.path}
            data-kind={node.kind}
            checked={isSelected}
            onChange={(e: ChangeEvent<HTMLInputElement>) =>
              onToggleSelect(node.path, node.kind, e.target.checked)
            }
          />
          <span className="pk-badge">{isDir ? '目录' : '章节'}</span>
          <span className="pk-label" title={node.label}>
            {node.label}
          </span>
          {node.path ? <span className="pk-path">{node.path}</span> : null}
        </label>
      </div>
      {isDir ? (
        <div className="pk-children" hidden={!node.expanded}>
          {node.expanded ? (
            <>
              {children.map((cp) =>
                nodes[cp] ? (
                  <PickerNodeView
                    key={cp}
                    path={cp}
                    nodes={nodes}
                    selected={selected}
                    toggleNode={toggleNode}
                    onToggleSelect={onToggleSelect}
                    onMore={onMore}
                  />
                ) : null,
              )}
              <MoreNode node={node} onMore={onMore} />
            </>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}

function MoreNode({
  node,
  onMore,
}: {
  node: PickerNodeData;
  onMore: (path: string, isIntersecting: boolean) => void;
}) {
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    if (typeof IntersectionObserver === 'undefined') return;
    const root = document.getElementById('picker-list');
    const states = new Map<Element, boolean>();
    const io = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          const prev = states.get(entry.target) ?? false;
          if (prev === entry.isIntersecting) continue;
          states.set(entry.target, entry.isIntersecting);
          if (entry.isIntersecting) onMore(node.path, true);
          else if (!entry.isIntersecting && prev) onMore(node.path, false);
        }
      },
      { root, rootMargin: '120px 0px' },
    );
    io.observe(el);
    return () => io.disconnect();
  }, [node.path, node.children.length, node.rendered, onMore]);

  const total = node.children.length;
  const rem = total - node.rendered;

  if (node.error) {
    return (
      <div
        ref={ref}
        className="pk-error"
        data-more-path={node.path}
        style={{ paddingLeft: `${30 + node.depth * 18}px` }}
      >
        加载失败：{node.error}
      </div>
    );
  }
  if (rem > 0) {
    return (
      <div ref={ref} className="pk-more" data-more-path={node.path}>
        <button
          type="button"
          className="pk-more-btn"
          data-picker-more={node.path}
          onClick={() => onMore(node.path, true)}
        >
          显示更多（已显示 {node.rendered} / {total}
          {node.loading ? '，正在加载…' : ''}）
        </button>
      </div>
    );
  }
  if (!node.loaded) {
    return (
      <div
        ref={ref}
        className="pk-loading"
        data-more-path={node.path}
        style={{ paddingLeft: `${30 + node.depth * 18}px` }}
      >
        {total ? '正在加载更多…' : '正在加载…'}
      </div>
    );
  }
  if (total === 0) {
    return (
      <div
        ref={ref}
        className="pk-empty-row"
        data-more-path={node.path}
        style={{ paddingLeft: `${30 + node.depth * 18}px` }}
      >
        空目录
      </div>
    );
  }
  return <div ref={ref} className="pk-more" data-more-path={node.path} hidden />;
}
