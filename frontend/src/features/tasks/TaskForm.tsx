// SPDX-License-Identifier: AGPL-3.0-only
// SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
/* 新建任务：类型选择 + 后端 schema 驱动的通用表单。 */

import { useEffect, useRef, useState, type ReactNode } from 'react';
import type {
  ContentTarget,
  FieldOption,
  TaskField,
  TaskSchema,
  TaskType,
} from '../../api/types';
import { isAbortError } from '../../kernel/view';
import { useServices } from '../../services/ServicesContext';

export type FormValues = Record<string, unknown>;

export function cloneValue(v: unknown): unknown {
  if (Array.isArray(v)) {
    return v.map((x) => (x && typeof x === 'object' ? { ...(x as object) } : x));
  }
  return v;
}

export function defaultFor(field: TaskField): unknown {
  switch (field.kind) {
    case 'boolean':
      return false;
    case 'multiselect':
    case 'text_list':
    case 'content_targets':
      return [];
    case 'number':
      return field.default !== undefined ? field.default : '';
    default:
      return field.default !== undefined ? field.default : '';
  }
}

export function valueFor(field: TaskField, values: FormValues): unknown {
  if (Object.prototype.hasOwnProperty.call(values, field.key)) return values[field.key];
  if (field.default !== undefined) return cloneValue(field.default);
  return defaultFor(field);
}

export function mergeValues(nextSchema: TaskSchema, prev: FormValues): FormValues {
  const out: FormValues = {};
  for (const field of nextSchema.fields ?? []) {
    const key = field.key;
    if (Object.prototype.hasOwnProperty.call(prev, key)) {
      out[key] = cloneValue(prev[key]);
    } else if (field.default !== undefined) {
      out[key] = cloneValue(field.default);
    } else {
      out[key] = defaultFor(field);
    }
  }
  return out;
}

export function fieldFullWidth(field: TaskField): boolean {
  return (
    ['content_targets', 'multiselect', 'text_list', 'suggest'].includes(field.kind) ||
    ['targets', 'format', 'name', 'tags', 'override'].includes(field.key)
  );
}

function errorText(err: unknown): string {
  const raw = err instanceof Error ? err.message : String(err);
  if (/HTTP 401/.test(raw)) {
    return '未授权：请点击右上角「授权」，勾选所需权限组后重试';
  }
  return raw;
}

export interface TaskFormProps {
  openTargetPicker: (opts: {
    initial: ContentTarget[];
    signal?: AbortSignal;
  }) => Promise<ContentTarget[] | null>;
  onCreated: () => void;
}

interface FieldControlProps {
  field: TaskField;
  value: unknown;
  onChange: (value: unknown) => void;
  onRemoveTarget: (idx: number) => void;
  onPickTargets: () => void;
}

function FieldControl({
  field,
  value,
  onChange,
  onRemoveTarget,
  onPickTargets,
}: FieldControlProps) {
  const key = field.key;
  const id = 'tf-' + key;
  const kind = field.kind;

  if (kind === 'boolean') {
    return (
      <input
        id={id}
        type="checkbox"
        data-field={key}
        checked={Boolean(value)}
        onChange={(e) => onChange(e.target.checked)}
      />
    );
  }

  if (kind === 'multiselect') {
    const options: FieldOption[] = Array.isArray(field.options) ? field.options : [];
    if (!options.length) return <div className="tp-hint">暂无可选项</div>;
    const picked = Array.isArray(value) ? value.map(String) : [];
    const orderedToggle = (val: string, checked: boolean) => {
      const next = new Set(picked);
      if (checked) next.add(val);
      else next.delete(val);
      onChange(options.map((o) => String(o.value)).filter((v) => next.has(v)));
    };
    const renderOption = (opt: FieldOption, idx: number) => (
      <label className="tp-option" key={`${String(opt.value)}-${idx}`}>
        <input
          type="checkbox"
          data-field={key}
          value={String(opt.value)}
          checked={picked.includes(String(opt.value))}
          onChange={(e) => orderedToggle(String(opt.value), e.target.checked)}
        />
        <span>{opt.label || String(opt.value)}</span>
      </label>
    );
    const groups: string[] = [];
    const byGroup = new Map<string, FieldOption[]>();
    for (const opt of options) {
      const name = String(opt.group || '');
      if (!byGroup.has(name)) {
        byGroup.set(name, []);
        groups.push(name);
      }
      byGroup.get(name)!.push(opt);
    }
    if (groups.length === 1 && !groups[0]) {
      return <div className="tp-multiselect">{options.map(renderOption)}</div>;
    }
    return (
      <div className="tp-multiselect">
        {groups.map((name) => (
          <div className="tp-opt-group" key={name}>
            {name ? <div className="tp-opt-title">{name}</div> : null}
            {(byGroup.get(name) ?? []).map(renderOption)}
          </div>
        ))}
      </div>
    );
  }

  if (kind === 'text_list') {
    const text = Array.isArray(value) ? value.join('\n') : String(value ?? '');
    return (
      <textarea
        id={id}
        data-field={key}
        rows={2}
        placeholder={field.placeholder}
        value={text}
        onChange={(e) => onChange(e.target.value)}
      />
    );
  }

  if (kind === 'content_targets') {
    const targets = Array.isArray(value) ? (value as ContentTarget[]) : [];
    return (
      <div className="tp-targets" data-targets-key={key}>
        <div className="tp-target-chips">
          {targets.length ? (
            targets.map((t, i) => (
              <span className="pk-chip" key={`${t.path || ''}-${i}`}>
                <span className="pk-chip-text" title={t.path || '根目录'}>
                  {t.path || '根目录'}
                </span>
                <button
                  type="button"
                  className="pk-chip-x"
                  data-remove-target={i}
                  data-target-key={key}
                  aria-label="移除"
                  onClick={() => onRemoveTarget(i)}
                >
                  ×
                </button>
              </span>
            ))
          ) : (
            <span className="tp-hint">尚未选择目标</span>
          )}
        </div>
        <button
          type="button"
          className="tp-btn"
          data-pick-targets={key}
          onClick={onPickTargets}
        >
          选择目标
        </button>
      </div>
    );
  }

  if (kind === 'select') {
    const options: FieldOption[] = Array.isArray(field.options) ? field.options : [];
    const cur = value === undefined || value === null ? '' : String(value);
    return (
      <select
        id={id}
        data-field={key}
        data-refresh={field.refresh ? '1' : undefined}
        value={cur}
        onChange={(e) => onChange(e.target.value)}
      >
        <option value="">请选择</option>
        {options.map((opt, idx) => (
          <option key={`${String(opt.value)}-${idx}`} value={String(opt.value)}>
            {opt.label || String(opt.value)}
          </option>
        ))}
      </select>
    );
  }

  if (kind === 'number') {
    const cur = value === undefined || value === null ? '' : String(value);
    return (
      <input
        id={id}
        type="number"
        data-field={key}
        value={cur}
        min={field.min}
        max={field.max}
        step={field.step}
        placeholder={field.placeholder}
        onChange={(e) => onChange(e.target.value)}
      />
    );
  }

  if (kind === 'suggest') {
    const options: FieldOption[] = Array.isArray(field.options) ? field.options : [];
    const listId = 'dl-' + key;
    const cur = value === undefined || value === null ? '' : String(value);
    return (
      <>
        <input
          id={id}
          type="text"
          data-field={key}
          value={cur}
          placeholder={field.placeholder}
          list={listId}
          autoComplete="off"
          onChange={(e) => onChange(e.target.value)}
        />
        <datalist id={listId}>
          {options.map((opt, idx) => (
            <option key={`${String(opt.value)}-${idx}`} value={String(opt.value)} />
          ))}
        </datalist>
      </>
    );
  }

  const cur = value === undefined || value === null ? '' : String(value);
  return (
    <input
      id={id}
      type="text"
      data-field={key}
      value={cur}
      placeholder={field.placeholder}
      autoComplete="off"
      onChange={(e) => onChange(e.target.value)}
    />
  );
}

export function TaskForm({ openTargetPicker, onCreated }: TaskFormProps) {
  const { api } = useServices();
  const [types, setTypes] = useState<TaskType[]>([]);
  const [typesLoading, setTypesLoading] = useState(true);
  const [typesError, setTypesError] = useState('');
  const [typeId, setTypeId] = useState('');
  const [schema, setSchema] = useState<TaskSchema | null>(null);
  const [schemaLoading, setSchemaLoading] = useState(false);
  const [schemaError, setSchemaError] = useState('');
  const [values, setValues] = useState<FormValues>({});
  const [msg, setMsg] = useState<{ text: string; kind: '' | 'ok' | 'error' }>({
    text: '',
    kind: '',
  });
  const [submitting, setSubmitting] = useState(false);

  const schemaSeqRef = useRef(0);
  const signalRef = useRef<AbortSignal | null>(null);
  const submittingRef = useRef(false);

  function readFormValues(sch: TaskSchema | null, vals: FormValues): FormValues {
    if (!sch) return {};
    const out: FormValues = {};
    for (const field of sch.fields ?? []) {
      const key = field.key;
      const v = vals[key];
      switch (field.kind) {
        case 'boolean':
          out[key] = Boolean(v);
          break;
        case 'multiselect':
          out[key] = Array.isArray(v) ? v.map(String) : [];
          break;
        case 'text_list':
          out[key] = Array.isArray(v)
            ? v.map(String)
            : String(v ?? '')
                .split('\n')
                .map((s) => s.trim())
                .filter(Boolean);
          break;
        case 'content_targets':
          out[key] = Array.isArray(v) ? cloneValue(v) : [];
          break;
        case 'number': {
          if (v === undefined || v === null || String(v).trim() === '') {
            out[key] = undefined;
            break;
          }
          const n = Number(v);
          out[key] = Number.isFinite(n) ? n : Number.NaN;
          break;
        }
        default:
          out[key] = String(v ?? '').trim();
      }
    }
    return out;
  }

  async function loadSchema(
    nextType: string,
    params: FormValues,
    preserve: boolean,
    signal?: AbortSignal,
  ) {
    const seq = ++schemaSeqRef.current;
    const sig = signal ?? signalRef.current ?? undefined;
    setMsg({ text: '', kind: '' });
    if (!nextType) {
      setSchema(null);
      setValues({});
      setSchemaError('');
      setSchemaLoading(false);
      return;
    }
    if (!preserve) {
      setSchema(null);
      setValues({});
      setSchemaError('');
      setSchemaLoading(true);
    }
    try {
      const data = await api.getTaskSchema(nextType, params, { signal: sig });
      if (seq !== schemaSeqRef.current || (sig?.aborted ?? false)) return;
      setSchema(data);
      setValues((prev) => mergeValues(data, prev));
      setSchemaError('');
      setSchemaLoading(false);
    } catch (err) {
      if (isAbortError(err) || seq !== schemaSeqRef.current) return;
      setSchema(null);
      setValues({});
      setSchemaError('表单加载失败：' + errorText(err));
      setSchemaLoading(false);
      setMsg({ text: '', kind: '' });
    }
  }

  async function loadTypes(signal: AbortSignal) {
    schemaSeqRef.current += 1;
    setTypesLoading(true);
    setTypesError('');
    setTypes([]);
    setTypeId('');
    setSchema(null);
    setSchemaLoading(false);
    setSchemaError('');
    setValues({});
    setMsg({ text: '', kind: '' });
    try {
      const list = await api.getTaskTypes({ signal });
      if (signal.aborted) return;
      const arr = Array.isArray(list) ? list : [];
      setTypes(arr);
      if (!arr.length) {
        setTypesLoading(false);
        return;
      }
      setTypeId(arr[0]!.id);
      setTypesLoading(false);
      await loadSchema(arr[0]!.id, {}, false, signal);
    } catch (err) {
      if (isAbortError(err)) return;
      setTypesLoading(false);
      setTypesError('任务类型加载失败：' + errorText(err));
    }
  }

  const loadTypesRef = useRef(loadTypes);

  useEffect(() => {
    const ac = new AbortController();
    signalRef.current = ac.signal;
    void loadTypesRef.current(ac.signal);
    return () => {
      ac.abort();
      signalRef.current = null;
      schemaSeqRef.current += 1;
    };
  }, []);

  function onTypeChange(nextType: string) {
    setTypeId(nextType);
    schemaSeqRef.current += 1;
    setSchema(null);
    setSchemaLoading(false);
    setSchemaError('');
    setValues({});
    setMsg({ text: '', kind: '' });
    if (!nextType) return;
    void loadSchema(nextType, {}, false);
  }

  function refreshForField(baseValues: FormValues) {
    if (!schema || !typeId) return;
    const prev = readFormValues(schema, baseValues);
    setValues(prev);
    void loadSchema(typeId, prev, true);
  }

  function onFieldChange(field: TaskField, newValue: unknown) {
    const next = { ...values, [field.key]: newValue };
    setValues(next);
    if (field.refresh && typeId) refreshForField(next);
  }

  async function pickTargets(key: string) {
    if (!schema) return;
    const prev = readFormValues(schema, values);
    setValues(prev);
    const initial = Array.isArray(prev[key]) ? (prev[key] as ContentTarget[]) : [];
    const picked = await openTargetPicker({
      initial,
      signal: signalRef.current ?? undefined,
    });
    const signal = signalRef.current;
    if (picked === null || !signal || signal.aborted) return;
    const next = { ...prev, [key]: picked };
    setValues(next);
  }

  function removeTarget(key: string, idx: number) {
    const prev = readFormValues(schema, values);
    const arr = Array.isArray(prev[key]) ? [...(prev[key] as unknown[])] : [];
    if (!Number.isInteger(idx) || idx < 0 || idx >= arr.length) return;
    arr.splice(idx, 1);
    const next = { ...prev, [key]: arr };
    setValues(next);
  }

  async function submitForm() {
    if (submittingRef.current || !schema || !typeId) return;
    const vals = readFormValues(schema, values);
    setValues(vals);
    const params: Record<string, unknown> = {};
    for (const field of schema.fields ?? []) {
      const key = field.key;
      const value = vals[key];
      const empty =
        value === undefined ||
        value === null ||
        value === '' ||
        (Array.isArray(value) && value.length === 0);
      if (field.required && empty) {
        setMsg({ text: `请填写：${field.label || key}`, kind: 'error' });
        return;
      }
      if (field.kind === 'boolean') {
        params[key] = Boolean(value);
        continue;
      }
      if (Array.isArray(value)) {
        params[key] = cloneValue(value);
        continue;
      }
      if (value === undefined || value === null || value === '') continue;
      if (field.kind === 'number') {
        if (typeof value !== 'number' || !Number.isFinite(value)) {
          setMsg({ text: `请输入有效数字：${field.label || key}`, kind: 'error' });
          return;
        }
        params[key] = value;
        continue;
      }
      params[key] = value;
    }
    submittingRef.current = true;
    setSubmitting(true);
    setMsg({ text: '正在创建任务…', kind: '' });
    try {
      const signal = signalRef.current ?? undefined;
      const out = await api.createTask(typeId, params, { signal });
      if (!signal || signal.aborted) return;
      const refs = Array.isArray(out?.tasks) ? out.tasks : [];
      const text =
        out?.message || (refs.length ? `已创建 ${refs.length} 个任务` : '已创建任务');
      setMsg({ text, kind: 'ok' });
      onCreated();
    } catch (err) {
      if (isAbortError(err)) return;
      setMsg({ text: '创建失败：' + errorText(err), kind: 'error' });
    } finally {
      submittingRef.current = false;
      setSubmitting(false);
    }
  }

  const selectDisabled =
    typesLoading ||
    Boolean(typesError) ||
    types.length === 0 ||
    schemaLoading ||
    submitting;

  function renderField(field: TaskField) {
    const value = valueFor(field, values);
    const labelContent = (
      <>
        <span className="tp-label-text">{field.label || field.key}</span>
        {field.required ? <b className="tp-req">*</b> : null}
      </>
    );
    const desc = field.description ? (
      <div className="tp-desc">{field.description}</div>
    ) : null;
    const cls =
      'tp-field' +
      (fieldFullWidth(field) ? ' full' : '') +
      (field.kind === 'boolean' ? ' tp-check-field' : '');
    const control = (
      <FieldControl
        field={field}
        value={value}
        onChange={(v) => onFieldChange(field, v)}
        onRemoveTarget={(idx) => removeTarget(field.key, idx)}
        onPickTargets={() => void pickTargets(field.key)}
      />
    );
    if (field.kind === 'boolean') {
      return (
        <div className={cls} data-field-wrap={field.key} key={field.key}>
          <label className="tp-check">
            {control}
            <span>{labelContent}</span>
          </label>
          {desc}
        </div>
      );
    }
    return (
      <div className={cls} data-field-wrap={field.key} key={field.key}>
        <label className="tp-label" htmlFor={`tf-${field.key}`}>
          {labelContent}
        </label>
        {control}
        {desc}
      </div>
    );
  }

  let formBody: ReactNode;
  if (typesLoading) {
    formBody = <div className="tp-form-empty">正在加载任务类型…</div>;
  } else if (typesError) {
    formBody = <div className="tp-form-error">{typesError}</div>;
  } else if (!types.length) {
    formBody = <div className="tp-form-empty">暂无可用的任务类型</div>;
  } else if (schemaLoading) {
    formBody = <div className="tp-form-empty">正在加载表单…</div>;
  } else if (schemaError) {
    formBody = <div className="tp-form-error">{schemaError}</div>;
  } else if (!schema) {
    formBody = <div className="tp-form-empty">请选择任务类型</div>;
  } else {
    const fields = schema.fields ?? [];
    formBody = (
      <>
        {schema.description ? <div className="tp-type-desc">{schema.description}</div> : null}
        {!fields.length ? (
          <div className="tp-form-empty">该类型没有可填写参数</div>
        ) : (
          <>
            {fields.map(renderField)}
            <div className="tp-form-actions">
              <button id="task-submit" className="tp-btn primary" type="submit" disabled={submitting}>
                创建任务
              </button>
            </div>
          </>
        )}
      </>
    );
  }

  return (
    <>
      <div className="tp-type-row">
        <label htmlFor="task-type-select">任务类型</label>
        <select
          id="task-type-select"
          disabled={selectDisabled}
          value={typeId}
          onChange={(e) => onTypeChange(e.target.value)}
        >
          {typesLoading ? <option value="">加载中…</option> : null}
          {!typesLoading && typesError ? <option value="">加载失败</option> : null}
          {!typesLoading && !typesError && !types.length ? (
            <option value="">暂无可用任务类型</option>
          ) : null}
          {!typesLoading && !typesError && types.length
            ? types.map((t) => (
                <option key={t.id} value={t.id} title={t.description || ''}>
                  {t.label || t.id}
                </option>
              ))
            : null}
        </select>
      </div>
      <form
        id="task-form"
        className="tp-form"
        noValidate
        onSubmit={(e) => {
          e.preventDefault();
          void submitForm();
        }}
      >
        {formBody}
      </form>
      <div
        id="task-form-msg"
        className={`tp-msg${msg.kind ? ' ' + msg.kind : ''}`}
        role="status"
      >
        {msg.text}
      </div>
    </>
  );
}
