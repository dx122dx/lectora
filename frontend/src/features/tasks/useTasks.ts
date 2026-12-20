// SPDX-License-Identifier: AGPL-3.0-only
// SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
/* 任务列表状态：轮询、筛选、详情展开、取消、删除与产物操作。 */

import { useEffect, useRef, useState } from 'react';
import type { Api } from '../../api/client';
import type { TaskInfo } from '../../api/types';
import { isAbortError } from '../../kernel/view';
import { idOf, kindLabel, type TaskFilters } from './tasksModel';

const LIST_POLL_MS = 1000;
const DETAIL_POLL_MS = 400;

function messageOf(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
}

export interface TasksState {
  tasks: TaskInfo[];
  loaded: boolean;
  expanded: Set<string>;
  details: Map<string, TaskInfo>;
  filters: TaskFilters;
  setFilters: (f: TaskFilters) => void;
  msg: { text: string; kind: '' | 'ok' | 'error' };
  busy: Set<string>;
  toggleExpand: (kind: string, key: string) => void;
  cancelTask: (kind: string, key: string) => Promise<void>;
  deleteTask: (kind: string, key: string) => Promise<boolean>;
  refreshNow: () => Promise<void>;
}

export function useTasks(api: Api): TasksState {
  const [tasks, setTasks] = useState<TaskInfo[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const [details, setDetails] = useState<Map<string, TaskInfo>>(new Map());
  const [filters, setFilters] = useState<TaskFilters>({ q: '', kind: '', state: '' });
  const [msg, setMsg] = useState<{ text: string; kind: '' | 'ok' | 'error' }>({
    text: '',
    kind: '',
  });
  const [busy, setBusy] = useState<Set<string>>(new Set());

  const activeRef = useRef(false);
  const signalRef = useRef<AbortSignal | null>(null);
  const listTimerRef = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const detailTimerRef = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const listInFlightRef = useRef(false);
  const detailInFlightRef = useRef(false);
  const tasksRef = useRef<TaskInfo[]>([]);
  const expandedRef = useRef<Set<string>>(new Set());
  const detailsRef = useRef<Map<string, TaskInfo>>(new Map());
  const loadTasksRef = useRef<() => Promise<void>>(async () => undefined);
  const refreshRef = useRef<() => Promise<void>>(async () => undefined);

  function clearTimers() {
    clearTimeout(listTimerRef.current);
    clearTimeout(detailTimerRef.current);
    listTimerRef.current = undefined;
    detailTimerRef.current = undefined;
  }

  function findTask(id: string): TaskInfo | undefined {
    return tasksRef.current.find((t) => idOf(t) === id);
  }

  function scheduleList() {
    clearTimeout(listTimerRef.current);
    listTimerRef.current = undefined;
    if (!activeRef.current || document.hidden) return;
    if (!tasksRef.current.some((t) => t.state === 'pending' || t.state === 'running')) return;
    listTimerRef.current = setTimeout(() => {
      listTimerRef.current = undefined;
      void loadTasks();
    }, LIST_POLL_MS);
  }

  function scheduleDetail() {
    clearTimeout(detailTimerRef.current);
    detailTimerRef.current = undefined;
    if (!activeRef.current || document.hidden || !expandedRef.current.size) return;
    const activeDetail = [...expandedRef.current].some((id) => {
      const t = detailsRef.current.get(id) || findTask(id);
      return Boolean(t && (t.state === 'pending' || t.state === 'running'));
    });
    if (!activeDetail) return;
    detailTimerRef.current = setTimeout(() => {
      detailTimerRef.current = undefined;
      void loadExpandedDetails();
    }, DETAIL_POLL_MS);
  }

  async function loadTasks() {
    if (!activeRef.current || listInFlightRef.current || !signalRef.current) return;
    const sig = signalRef.current;
    listInFlightRef.current = true;
    try {
      const data = await api.listTasks({ signal: sig });
      if (!activeRef.current) return;
      const list = Array.isArray(data) ? data : [];
      tasksRef.current = list;
      setTasks(list);
      setLoaded(true);
      setMsg({
        text: list.length ? '' : '还没有任务，可在左侧选择类型新建。',
        kind: '',
      });
      scheduleList();
      scheduleDetail();
      if (expandedRef.current.size && !detailInFlightRef.current) {
        void loadExpandedDetails();
      }
    } catch (err) {
      if (isAbortError(err)) return;
      if (!activeRef.current) return;
      setMsg({ text: '任务列表加载失败：' + messageOf(err), kind: 'error' });
      scheduleList();
      if (listTimerRef.current === undefined && !document.hidden) {
        listTimerRef.current = setTimeout(() => {
          listTimerRef.current = undefined;
          void loadTasks();
        }, 2000);
      }
    } finally {
      if (signalRef.current === sig) listInFlightRef.current = false;
    }
  }

  async function loadExpandedDetails() {
    if (!activeRef.current || detailInFlightRef.current || !signalRef.current) return;
    const sig = signalRef.current;
    detailInFlightRef.current = true;
    let fetched = false;
    try {
      for (const id of [...expandedRef.current]) {
        if (!activeRef.current || !signalRef.current || signalRef.current.aborted) break;
        const detail = detailsRef.current.get(id);
        const base = findTask(id);
        const cur = detail || base;
        if (!cur) continue;
        if (detail && detail.state !== 'pending' && detail.state !== 'running') continue;
        if (!base && detail && detail.state !== 'pending' && detail.state !== 'running') continue;
        const kind = cur.kind;
        const key = cur.key;
        if (!kind || key === undefined) continue;
        try {
          const snap = await api.getTask(kind, key, { signal: sig });
          if (!activeRef.current) return;
          const next = new Map(detailsRef.current);
          next.set(id, snap);
          detailsRef.current = next;
          setDetails(next);
          fetched = true;
        } catch (err) {
          if (isAbortError(err)) return;
        }
      }
    } finally {
      if (signalRef.current === sig) detailInFlightRef.current = false;
      if (fetched) scheduleDetail();
    }
  }

  async function loadDetail(kind: string, key: string) {
    if (!activeRef.current || !signalRef.current) return;
    const sig = signalRef.current;
    try {
      const snap = await api.getTask(kind, key, { signal: sig });
      if (!activeRef.current) return;
      const id = idOf({ kind, key });
      const next = new Map(detailsRef.current);
      next.set(id, snap);
      detailsRef.current = next;
      setDetails(next);
    } catch (err) {
      if (isAbortError(err)) return;
    }
    scheduleDetail();
  }

  async function refreshNow() {
    if (!activeRef.current) return;
    clearTimers();
    if (listInFlightRef.current) {
      setTimeout(() => {
        if (activeRef.current) void loadTasks();
      }, 120);
    } else {
      await loadTasks();
    }
    if (expandedRef.current.size && !detailInFlightRef.current) {
      await loadExpandedDetails();
    }
  }

  function toggleExpand(kind: string, key: string) {
    const id = idOf({ kind, key });
    if (expandedRef.current.has(id)) {
      const next = new Set(expandedRef.current);
      next.delete(id);
      expandedRef.current = next;
      setExpanded(next);
      scheduleDetail();
      return;
    }
    const next = new Set(expandedRef.current);
    next.add(id);
    expandedRef.current = next;
    setExpanded(next);
    void loadDetail(kind, key);
  }

  function markBusy(id: string, on: boolean) {
    setBusy((prev) => {
      const next = new Set(prev);
      if (on) next.add(id);
      else next.delete(id);
      return next;
    });
  }

  async function cancelTask(kind: string, key: string) {
    const id = idOf({ kind, key });
    markBusy(id, true);
    try {
      await api.cancelTask(kind, key, { signal: signalRef.current ?? undefined });
      setMsg({ text: '', kind: '' });
      await refreshNow();
    } catch (err) {
      if (!isAbortError(err)) {
        setMsg({ text: '取消失败：' + messageOf(err), kind: 'error' });
      }
    } finally {
      markBusy(id, false);
    }
  }

  async function deleteTask(kind: string, key: string): Promise<boolean> {
    const label = `${kindLabel(kind)} ${key}`;
    if (
      !window.confirm(
        `删除任务「${label}」？\n运行中的任务会先请求取消，收尾后自动清理临时目录与产物。`,
      )
    ) {
      return false;
    }
    const id = idOf({ kind, key });
    markBusy(id, true);
    try {
      await api.deleteTask(kind, key, { signal: signalRef.current ?? undefined });
      const nextExpanded = new Set(expandedRef.current);
      nextExpanded.delete(id);
      expandedRef.current = nextExpanded;
      setExpanded(nextExpanded);
      const nextDetails = new Map(detailsRef.current);
      nextDetails.delete(id);
      detailsRef.current = nextDetails;
      setDetails(nextDetails);
      setMsg({ text: '', kind: '' });
      await refreshNow();
      return true;
    } catch (err) {
      if (!isAbortError(err)) {
        setMsg({ text: '删除失败：' + messageOf(err), kind: 'error' });
      }
      return false;
    } finally {
      markBusy(id, false);
    }
  }

  loadTasksRef.current = loadTasks;
  refreshRef.current = refreshNow;

  useEffect(() => {
    const ac = new AbortController();
    signalRef.current = ac.signal;
    activeRef.current = true;
    const onVisibility = () => {
      if (!activeRef.current) return;
      if (document.hidden) {
        clearTimers();
      } else {
        void refreshRef.current();
      }
    };
    document.addEventListener('visibilitychange', onVisibility);
    void loadTasksRef.current();
    return () => {
      activeRef.current = false;
      ac.abort();
      signalRef.current = null;
      document.removeEventListener('visibilitychange', onVisibility);
      clearTimeout(listTimerRef.current);
      clearTimeout(detailTimerRef.current);
      listTimerRef.current = undefined;
      detailTimerRef.current = undefined;
      listInFlightRef.current = false;
      detailInFlightRef.current = false;
    };
  }, []);

  return {
    tasks,
    loaded,
    expanded,
    details,
    filters,
    setFilters,
    msg,
    busy,
    toggleExpand,
    cancelTask,
    deleteTask,
    refreshNow,
  };
}
