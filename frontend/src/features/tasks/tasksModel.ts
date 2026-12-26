// SPDX-License-Identifier: AGPL-3.0-only
// SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
/* 任务列表展示模型：状态/类型文案、筛选与汇总。 */

import type { TaskInfo } from '../../api/types';

export interface TaskFilters {
  q: string;
  kind: string;
  state: string;
}

export const STATE_LABEL: Record<string, string> = {
  pending: '等待中',
  running: '进行中',
  done: '已完成',
  error: '失败',
  cancelled: '已取消',
};

export const KIND_LABEL: Record<string, string> = {
  export: '导出',
  source: '数据源更新',
  placeholder: '占位符加载',
  script: '脚本',
  'image-cache': '图片缓存',
};

export const KIND_ORDER = ['export', 'source', 'placeholder', 'script', 'image-cache'];

export function idOf(t: { kind?: string; key?: string }): string {
  return String(t.kind ?? '') + '\0' + String(t.key ?? '');
}

export function stateLabel(s?: string): string {
  return STATE_LABEL[s ?? ''] ?? s ?? '未知';
}

export function kindLabel(k?: string): string {
  return KIND_LABEL[k ?? ''] ?? k ?? '未知类型';
}

export function taskTitle(t: TaskInfo): string {
  return t.title || `${t.kind ?? ''}:${t.key ?? ''}`;
}

export function fmtBytes(n: number): string {
  const v = Math.max(0, Number(n) || 0);
  if (v < 1024) return `${Math.floor(v)} B`;
  if (v < 1048576) return `${(v / 1024).toFixed(1)} kB`;
  if (v < 1073741824) return `${(v / 1048576).toFixed(1)} MB`;
  return `${(v / 1073741824).toFixed(2)} GB`;
}

export function fmtProgress(done: number, total: number, mode?: string): string {
  const d = Math.max(0, Number(done) || 0);
  const t = Math.max(0, Number(total) || 0);
  if (mode === 'bytes') {
    return t > 0 ? `${fmtBytes(d)} / ${fmtBytes(t)}` : fmtBytes(d);
  }
  return t > 0 ? `${d} / ${t} 项` : `${d} 项`;
}

export function fmtEta(seconds?: number | null): string {
  if (seconds == null || !Number.isFinite(seconds)) return '';
  const s = Math.max(0, Math.floor(seconds));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const rem = s % 60;
  return `${h}:${String(m).padStart(2, '0')}:${String(rem).padStart(2, '0')}`;
}

export function fmtElapsed(seconds?: number): string {
  const s = Math.max(0, Math.floor(Number(seconds) || 0));
  if (s < 60) return `${s}s`;
  if (s < 3600) return `${Math.floor(s / 60)}m${String(s % 60).padStart(2, '0')}s`;
  return `${Math.floor(s / 3600)}h${String(Math.floor((s % 3600) / 60)).padStart(2, '0')}m`;
}

export function filteredTasks(tasks: TaskInfo[], filters: TaskFilters): TaskInfo[] {
  const q = filters.q.trim().toLowerCase();
  return tasks.filter((t) => {
    if (filters.kind && t.kind !== filters.kind) return false;
    if (filters.state && t.state !== filters.state) return false;
    if (!q) return true;
    const hay = [t.title, t.kind, t.key, t.id, kindLabel(t.kind), taskTitle(t)]
      .filter(Boolean)
      .join('\n')
      .toLowerCase();
    return hay.includes(q);
  });
}

export function kindOptions(tasks: TaskInfo[], currentKind: string): string[] {
  const kinds: string[] = [];
  for (const k of KIND_ORDER) if (tasks.some((t) => t.kind === k)) kinds.push(k);
  for (const t of tasks) if (t.kind && !kinds.includes(t.kind)) kinds.push(t.kind);
  if (currentKind && !kinds.includes(currentKind)) kinds.push(currentKind);
  return kinds;
}

export function summaryText(tasks: TaskInfo[]): string {
  const running = tasks.filter((t) => t.state === 'pending' || t.state === 'running').length;
  const failed = tasks.filter((t) => t.state === 'error').length;
  let text = `进行中 ${running} · 全部 ${tasks.length}`;
  if (failed) text += ` · 失败 ${failed}`;
  return text;
}
