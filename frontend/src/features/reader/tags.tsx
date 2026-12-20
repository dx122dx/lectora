// SPDX-License-Identifier: AGPL-3.0-only
// SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
/* 条目标签展示：归一化多种输入形态并渲染徽标。 */

import type { TreeMeta } from '../../api/types';

export function normalizeTags(raw: unknown): string[] {
  if (raw === undefined || raw === null) return [];
  if (Array.isArray(raw)) return raw.map((x) => String(x).trim()).filter(Boolean);
  let s = String(raw).trim();
  if (!s) return [];
  if (s.startsWith('[') && s.endsWith(']')) s = s.slice(1, -1);
  return s
    .split(/[,，;；、]+/)
    .map((x) => x.trim())
    .filter(Boolean);
}

export function TagBadges({ meta }: { meta?: TreeMeta | null }) {
  if (!meta) return null;
  const items = normalizeTags(meta.tags);
  if (!items.length) return null;
  return (
    <span className="tag-list">
      {items.map((t, i) => (
        <span className="tag-badge" key={`${t}-${i}`}>
          {t}
        </span>
      ))}
    </span>
  );
}
