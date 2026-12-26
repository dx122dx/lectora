// SPDX-License-Identifier: AGPL-3.0-only
// SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
/* 后端 JSON 与流式响应类型，对应 src/lectora/webview/contracts.py 与 routes.py。 */

export interface Crumb {
  name?: string;
  title?: string;
}

export interface TreeMeta {
  tags?: string | string[];
  [key: string]: unknown;
}

export interface TreeNode {
  kind?: string;
  name?: string;
  path?: string;
  title?: string;
  n?: number;
  meta?: TreeMeta | null;
}

export interface SearchHit extends TreeNode {
  chain?: Crumb[];
}

export interface RootInfo {
  kind?: string;
  name?: string;
  path?: string;
  title?: string;
  description?: string;
  source?: string;
}

export interface StreamHead {
  total?: number;
  root?: RootInfo;
}

export interface ChapterData {
  state?: string;
  path?: string;
  title?: string;
  name?: string;
  author?: string;
  description?: string;
  meta?: Record<string, unknown>;
  chain?: Crumb[];
  html?: string;
  index?: number;
  total?: number;
  prev?: string | null;
  next?: string | null;
  is_dir?: boolean;
  error?: string;
}

export interface ChapterFetchResult {
  ok: boolean;
  status: number;
  chapter?: ChapterData;
  error?: string;
}

export interface CountsResponse {
  counts?: Record<string, number>;
}

export interface AuthGroup {
  id: string;
  label?: string;
  type?: string;
  permission?: string[];
  _cover?: boolean | null;
}

export interface AuthInfo {
  authorized?: boolean;
  kind?: string;
  name?: string;
  permissions?: string[];
  issued_at?: number;
  expires_at?: number;
  renew?: {
    allowed?: boolean;
    max_duration?: number;
    max_expires_at?: number;
  };
}

export interface AuthPermissionsResponse {
  groups?: AuthGroup[];
  asking_code?: { length?: number };
}

export interface HttpResult<T = unknown> {
  ok: boolean;
  status: number;
  data?: T;
  error?: string;
}

export interface AuthRequestPayload {
  groups: string[];
  client_id: string;
  code?: string;
}

export interface TaskFileMap {
  [name: string]: unknown;
}

export interface TaskStage {
  depth?: number;
  phase?: string;
  title?: string;
  mode?: string;
  done?: number;
  total?: number;
  current?: string;
  eta?: number | null;
}

export interface TaskInfo {
  id?: string;
  kind?: string;
  key?: string;
  title?: string;
  state?: string;
  phase?: string;
  mode?: string;
  done?: number;
  total?: number;
  eta?: number | null;
  elapsed?: number;
  message?: string;
  current?: string;
  stages?: TaskStage[];
  error?: string;
  files?: TaskFileMap;
  logs?: string[];
}

export interface TaskType {
  id: string;
  label?: string;
  description?: string;
}

export interface FieldOption {
  value: string | number | boolean;
  label?: string;
  group?: string;
}

export interface TaskField {
  key: string;
  kind: string;
  label?: string;
  description?: string;
  required?: boolean;
  default?: unknown;
  placeholder?: string;
  options?: FieldOption[];
  refresh?: boolean;
  min?: number;
  max?: number;
  step?: number;
}

export interface TaskSchema {
  description?: string;
  fields?: TaskField[];
}

export interface TaskRef {
  kind: string;
  key: string;
}

export interface TaskCreateResult {
  tasks?: TaskRef[];
  message?: string;
}

export interface ContentTarget {
  path: string;
  kind: 'dir' | 'md';
}

export interface UiPage {
  id: string;
  namespace: string;
  name: string;
  title?: string;
  description?: string;
  icon?: string;
  nav?: boolean;
  order?: number;
  url: string;
  permissions?: string[];
}

export interface UiPanelAction {
  label: string;
  uri: string;
  confirm?: string;
}

export interface UiPanelField {
  label: string;
  value: string;
}

export interface UiPanelBlock {
  type: 'text' | 'fields' | 'actions';
  text?: string;
  fields?: UiPanelField[];
  actions?: UiPanelAction[];
}

export interface UiPanel {
  id: string;
  namespace: string;
  name: string;
  title?: string;
  description?: string;
  slot: string;
  order?: number;
  source?: string;
  blocks: UiPanelBlock[];
  permissions?: string[];
}

export interface UiResponse {
  shell?: string;
  pages: UiPage[];
  panels: UiPanel[];
  options?: {
    output_dir?: string;
  };
}
