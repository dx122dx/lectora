// SPDX-License-Identifier: AGPL-3.0-only
// SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
/* 任务页：任务列表、动态新建表单与内容选择器。 */

import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import type { ContentTarget, TaskInfo } from '../../api/types';
import { downloadTaskFile } from '../../kernel/download';
import { useServices } from '../../services/ServicesContext';
import { ContentPicker, type PickerSession } from './ContentPicker';
import { TaskForm } from './TaskForm';
import {
  filteredTasks,
  fmtElapsed,
  idOf,
  kindLabel,
  kindOptions,
  stateLabel,
  summaryText,
  taskTitle,
} from './tasksModel';
import { useTasks } from './useTasks';

interface PickerOpenState extends PickerSession {
  resolve: (value: ContentTarget[] | null) => void;
}

export function TasksPage() {
  const { api, transport } = useServices();
  const navigate = useNavigate();
  const tasks = useTasks(api);

  const pickerRef = useRef<PickerOpenState | null>(null);
  const pickerSeq = useRef(0);
  const [picker, setPicker] = useState<PickerOpenState | null>(null);

  useLayoutEffect(() => {
    document.body.dataset.page = 'tasks';
    return () => {
      document.body.dataset.page = 'reader';
    };
  }, []);

  const openTargetPicker = useCallback(
    ({ initial, signal }: { initial: ContentTarget[]; signal?: AbortSignal }) =>
      new Promise<ContentTarget[] | null>((resolve) => {
        if (signal?.aborted) {
          resolve(null);
          return;
        }
        const old = pickerRef.current;
        if (old) old.resolve(null);
        pickerSeq.current += 1;
        const next: PickerOpenState = {
          id: pickerSeq.current,
          initial,
          signal,
          resolve,
        };
        pickerRef.current = next;
        setPicker(next);
      }),
    [],
  );

  const closePicker = useCallback((value: ContentTarget[] | null) => {
    const cur = pickerRef.current;
    if (!cur) return;
    pickerRef.current = null;
    setPicker(null);
    cur.resolve(value);
  }, []);

  useEffect(
    () => () => {
      const cur = pickerRef.current;
      if (cur) {
        pickerRef.current = null;
        cur.resolve(null);
      }
    },
    [],
  );

  const filtered = filteredTasks(tasks.tasks, tasks.filters);
  const kindOpts = kindOptions(tasks.tasks, tasks.filters.kind);
  const summary = tasks.loaded ? summaryText(tasks.tasks) : '';

  return (
    <section id="tasks-page" aria-label="任务">
      <div className="tp-shell">
        <header className="tp-header">
          <div className="tp-title-wrap">
            <button
              id="btn-back-reader"
              className="tp-btn"
              type="button"
              onClick={() => navigate('/reader')}
            >
              返回阅读
            </button>
            <div>
              <h1>任务</h1>
              <p className="tp-sub">新建任务，查看进度、日志与产物</p>
            </div>
          </div>
          <div id="tasks-summary" className="tp-summary">
            {summary}
          </div>
        </header>

        <div className="tp-layout">
          <aside className="tp-card" id="task-new-card">
            <div className="tp-card-head">
              <h2>新建任务</h2>
              <span className="tp-hint">选择类型后填写对应表单</span>
            </div>
            <TaskForm
              openTargetPicker={openTargetPicker}
              onCreated={() => {
                void tasks.refreshNow();
              }}
            />
          </aside>

          <main className="tp-main">
            <div className="tp-toolbar">
              <input
                id="task-search"
                type="search"
                placeholder="搜索标题、类型或标识"
                autoComplete="off"
                value={tasks.filters.q}
                onChange={(e) =>
                  tasks.setFilters({ ...tasks.filters, q: e.target.value })
                }
              />
              <select
                id="task-kind-filter"
                aria-label="按类型筛选"
                value={tasks.filters.kind}
                onChange={(e) =>
                  tasks.setFilters({ ...tasks.filters, kind: e.target.value })
                }
              >
                <option value="">全部类型</option>
                {kindOpts.map((k) => (
                  <option key={k} value={k}>
                    {kindLabel(k)}
                  </option>
                ))}
              </select>
              <select
                id="task-state-filter"
                aria-label="按状态筛选"
                value={tasks.filters.state}
                onChange={(e) =>
                  tasks.setFilters({ ...tasks.filters, state: e.target.value })
                }
              >
                <option value="">全部状态</option>
                <option value="pending">等待中</option>
                <option value="running">进行中</option>
                <option value="done">已完成</option>
                <option value="error">失败</option>
                <option value="cancelled">已取消</option>
              </select>
              <button
                id="btn-task-refresh"
                className="tp-btn"
                type="button"
                onClick={() => void tasks.refreshNow()}
              >
                刷新
              </button>
            </div>
            <div
              id="task-list-msg"
              className={`tp-msg${tasks.msg.kind ? ' ' + tasks.msg.kind : ''}`}
              role="status"
            >
              {tasks.msg.text}
            </div>
            <div id="task-list" className="tp-list" aria-live="polite">
              {filtered.map((t) => {
                const id = idOf(t);
                return (
                  <TaskRow
                    key={id}
                    task={t}
                    detail={tasks.details.get(id)}
                    expanded={tasks.expanded.has(id)}
                    busy={tasks.busy.has(id)}
                    onToggle={() => tasks.toggleExpand(t.kind ?? '', t.key ?? '')}
                    onCancel={() => void tasks.cancelTask(t.kind ?? '', t.key ?? '')}
                    onDelete={() => void tasks.deleteTask(t.kind ?? '', t.key ?? '')}
                    onDownload={(kind, key, name) => {
                      void downloadTaskFile(transport, kind, key, name);
                    }}
                  />
                );
              })}
            </div>
            <div
              id="task-list-empty"
              className="tp-empty"
              hidden={!tasks.loaded || filtered.length > 0}
            >
              {tasks.tasks.length ? '没有匹配筛选条件的任务' : '暂无任务'}
            </div>
          </main>
        </div>
      </div>
      <ContentPicker
        session={picker ? { id: picker.id, initial: picker.initial, signal: picker.signal } : null}
        onClose={closePicker}
      />
    </section>
  );
}

function TaskRow({
  task,
  detail,
  expanded,
  busy,
  onToggle,
  onCancel,
  onDelete,
  onDownload,
}: {
  task: TaskInfo;
  detail: TaskInfo | undefined;
  expanded: boolean;
  busy: boolean;
  onToggle: () => void;
  onCancel: () => void;
  onDelete: () => void;
  onDownload: (kind: string, key: string, name: string) => void;
}) {
  const view = expanded && detail ? { ...task, ...detail } : task;
  const state = view.state ?? '';
  const running = state === 'pending' || state === 'running';
  const done = Number(view.done) || 0;
  const total = Number(view.total) || 0;
  const pct = total > 0 ? Math.min(100, Math.max(0, (done * 100) / total)) : 0;
  const files = Object.keys(view.files ?? {});
  const logs = Array.isArray(view.logs) ? view.logs : [];
  const stages = Array.isArray(view.stages) ? view.stages : [];
  const kind = view.kind ?? '';
  const key = view.key ?? '';

  return (
    <article
      className={`task-row${expanded ? ' open' : ''}${running ? ' running' : ''}`}
      data-kind={kind}
      data-key={key}
    >
      <div className="task-row-main">
        <button
          type="button"
          className="task-toggle"
          data-action="toggle"
          data-kind={kind}
          data-key={key}
          aria-expanded={expanded ? 'true' : 'false'}
          onClick={onToggle}
        >
          <span className={`task-state st-${state}`}>
            <i />
            {stateLabel(state)}
          </span>
          <span className="task-title" title={taskTitle(view)}>
            {taskTitle(view)}
          </span>
          <span className="task-kind">{kindLabel(view.kind)}</span>
          <span className="task-id" title={key}>
            {key}
          </span>
          <span className="task-elapsed">{fmtElapsed(view.elapsed)}</span>
          <span className="task-files-count">{files.length} 产物</span>
          <span className="task-caret">{expanded ? '▾' : '▸'}</span>
        </button>
        <div className="task-row-actions">
          {running ? (
            <button
              type="button"
              className="tp-btn sm"
              data-action="cancel"
              data-kind={kind}
              data-key={key}
              disabled={busy}
              onClick={onCancel}
            >
              取消
            </button>
          ) : null}
          <button
            type="button"
            className="tp-btn sm danger"
            data-action="delete"
            data-kind={kind}
            data-key={key}
            disabled={busy}
            onClick={onDelete}
          >
            删除
          </button>
        </div>
      </div>
      {total > 0 || running ? (
        <div className="task-progress-row">
          <span className="task-progress-label" title={view.phase || ''}>
            {view.phase || '—'}
          </span>
          <div className="task-bar">
            <i style={{ width: `${pct.toFixed(1)}%` }} />
          </div>
          <span className="task-progress-text">
            {done}/{total}
            {view.current ? ` · ${view.current}` : ''}
          </span>
        </div>
      ) : null}
      {stages.length ? (
        <div className="task-stages">
          {stages.map((stage, idx) => {
            const sDone = Number(stage.done) || 0;
            const sTotal = Number(stage.total) || 0;
            const sPct =
              sTotal > 0 ? Math.min(100, Math.max(0, (sDone * 100) / sTotal)) : 0;
            const depth = Math.max(0, Number(stage.depth) || 0);
            return (
              <div
                key={`${depth}:${stage.title ?? stage.phase ?? ''}:${idx}`}
                className="task-stage-row"
                style={{ paddingLeft: `${Math.max(0, depth - 1) * 12}px` }}
              >
                <span className="task-stage-title" title={stage.title || stage.phase || '阶段'}>
                  {stage.title || stage.phase || '阶段'}
                </span>
                <div className="task-bar task-stage-bar">
                  <i style={{ width: `${sPct.toFixed(1)}%` }} />
                </div>
                <span className="task-stage-text">
                  {sDone}/{sTotal}
                  {stage.current ? ` · ${stage.current}` : ''}
                </span>
              </div>
            );
          })}
        </div>
      ) : null}
      {expanded ? (
        <div className="task-detail">
          <div className="task-detail-grid">
            <div>
              <span>任务 ID</span>
              <b>{view.id || '—'}</b>
            </div>
            <div>
              <span>标识</span>
              <b>
                {view.kind}:{view.key}
              </b>
            </div>
            <div>
              <span>状态</span>
              <b>{stateLabel(view.state)}</b>
            </div>
            <div>
              <span>进度</span>
              <b>
                {view.done || 0} / {view.total || 0}
              </b>
            </div>
            <div>
              <span>耗时</span>
              <b>{fmtElapsed(view.elapsed)}</b>
            </div>
          </div>
          {view.message ? <div className="task-message">{view.message}</div> : null}
          {view.current ? <div className="task-current">当前：{view.current}</div> : null}
          {view.error ? <div className="task-error">{view.error}</div> : null}
          {files.length ? (
            <div className="task-files">
              <div className="task-section-title">产物（{files.length}）</div>
              <div className="task-file-list">
                {files.map((name) => (
                  <button
                    key={name}
                    type="button"
                    className="tp-file-btn"
                    data-action="download"
                    data-kind={kind}
                    data-key={key}
                    data-file={name}
                    onClick={() => onDownload(kind, key, name)}
                  >
                    下载 {name}
                  </button>
                ))}
              </div>
            </div>
          ) : null}
          <div className="task-section-title">日志</div>
          <pre className="task-logs">{logs.length ? logs.join('\n') : '（暂无日志）'}</pre>
        </div>
      ) : null}
    </article>
  );
}
