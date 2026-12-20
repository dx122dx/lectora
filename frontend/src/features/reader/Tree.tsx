// SPDX-License-Identifier: AGPL-3.0-only
// SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
/* 目录树：嵌套节点、展开状态与定位联动。 */

import {
  useCallback,
  useEffect,
  type Dispatch,
  type MouseEvent,
  type SetStateAction,
} from 'react';
import type { TreeNode } from '../../api/types';
import { useServices } from '../../services/ServicesContext';
import { CountBadge } from './CountBadge';
import { StreamList } from './StreamList';
import { TagBadges } from './tags';
import { useNodeStream } from './hooks';

export interface TreeReveal {
  path: string;
  seq: number;
}

export interface TreeProps {
  selected: { path: string | null; kind: string | null };
  setSelected: (sel: { path: string; kind: string }) => void;
  expanded: Set<string>;
  setExpanded: Dispatch<SetStateAction<Set<string>>>;
  onOpenDir: (path: string) => void;
  onOpenChapter: (path: string) => void;
  reveal: TreeReveal | null;
  onRevealRendered?: (path: string) => void;
}

interface NodeProps extends TreeProps {
  node: TreeNode;
}

function TreeNodeView(props: NodeProps) {
  const { node, selected, expanded, setExpanded, setSelected, onOpenDir, onOpenChapter } = props;
  const path = node.path ?? '';
  const kind = node.kind === 'md' ? 'md' : 'dir';
  const isSel = selected.path === path;
  const isOpen = expanded.has(path);

  function onRowClick(e: MouseEvent<HTMLDivElement>) {
    const target = e.target as Element;
    const twist = target.closest('.twist');
    if (twist && !twist.classList.contains('leaf')) {
      if (kind === 'dir') {
        setExpanded((prev) => {
          const next = new Set(prev);
          if (next.has(path)) next.delete(path);
          else next.add(path);
          return next;
        });
      }
      return;
    }
    setSelected({ path, kind });
    if (kind === 'dir') onOpenDir(path);
    else onOpenChapter(path);
  }

  const showBadge = !(kind === 'dir' && !node.name);
  const inner = (
    <>
      <span className={`twist${kind === 'md' ? ' leaf' : ''}`}>▶</span>
      {showBadge ? <span className="b2">{node.name ?? ''}</span> : null}
      <span className="tlabel" title={node.title ?? ''}>
        {node.title ?? ''}
      </span>
      <TagBadges meta={node.meta} />
      {kind === 'dir' ? (
        <CountBadge
          path={path}
          root="tree"
          initial={node.n}
          format="plain"
          noObserve={path === ''}
        />
      ) : null}
    </>
  );

  if (kind === 'md') {
    return (
      <div
        className={`tnode${isSel ? ' sel' : ''}`}
        data-path={path}
        data-kind="md"
      >
        <div className="tnode-row" onClick={onRowClick}>
          {inner}
        </div>
      </div>
    );
  }

  return (
    <div
      className={`tnode${isOpen ? ' open' : ''}${isSel ? ' sel' : ''}`}
      data-path={path}
      data-kind="dir"
    >
      <div className="tnode-row" onClick={onRowClick}>
        {inner}
      </div>
      <div className="children" data-loaded={isOpen ? '1' : '0'} data-total="0">
        {isOpen ? <TreeChildren {...props} parentPath={path} /> : null}
      </div>
    </div>
  );
}

function TreeChildren(
  props: TreeProps & { parentPath: string },
) {
  const { parentPath, ...rest } = props;
  const { dataStream } = useServices();
  const state = useNodeStream(parentPath, true);

  return (
    <StreamList
      state={state}
      dataStream={dataStream}
      root="tree"
      rowKey={(item, idx) => item.path ?? String(idx)}
      row={(item) => <TreeNodeView {...rest} node={item} />}
      revealPath={rest.reveal?.path ?? null}
      onReveal={rest.onRevealRendered}
    />
  );
}

export function Tree(props: TreeProps) {
  const { dataStream } = useServices();
  const { setExpanded, reveal } = props;
  const rootStream = useNodeStream('', true);
  const rootTitle = rootStream.head ? rootStream.head.root?.title || '根目录' : '目录';

  useEffect(() => {
    if (!reveal) return;
    const ac = new AbortController();
    const parts = reveal.path.split('/').filter(Boolean);
    void (async () => {
      for (let i = 0; i < parts.length; i += 1) {
        if (ac.signal.aborted) return;
        const parent = parts.slice(0, i).join('/');
        setExpanded((prev) => {
          if (prev.has(parent)) return prev;
          const next = new Set(prev);
          next.add(parent);
          return next;
        });
        const child = parts.slice(0, i + 1).join('/');
        const ok = await dataStream.waitForNodeItem(parent, child, ac.signal);
        if (!ok || ac.signal.aborted) return;
      }
    })();
    return () => ac.abort();
  }, [reveal, setExpanded, dataStream]);

  const rootNode: TreeNode = {
    kind: 'dir',
    name: '',
    path: '',
    title: rootTitle,
    n: 0,
  };

  return <TreeNodeView {...props} node={rootNode} />;
}

export function useRevealHandler(): (path: string) => void {
  return useCallback((target: string) => {
    const all = document.querySelectorAll('#tree .tnode');
    for (const n of all) {
      const el = n as HTMLElement;
      if ((el.dataset.path || '') === target) {
        if (el.dataset.kind === 'md') el.scrollIntoView({ block: 'nearest' });
        return;
      }
    }
  }, []);
}
