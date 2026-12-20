// SPDX-License-Identifier: AGPL-3.0-only
// SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
/* 目录计数徽标：进入视口后批量求值，共享同路径缓存。 */

import { useEffect, useRef, useState } from 'react';
import { useServices } from '../../services/ServicesContext';
import type { CountRoot } from './counts';

export interface CountBadgeProps {
  path: string;
  root: CountRoot;
  initial?: number;
  format: 'dir' | 'plain';
  noObserve?: boolean;
}

export function CountBadge({ path, root, initial, format, noObserve }: CountBadgeProps) {
  const { counts } = useServices();
  const direct = initial !== undefined && initial > 0;
  const [value, setValue] = useState<number | undefined>(() => {
    if (direct) return initial;
    return counts.get(path);
  });
  const ref = useRef<HTMLSpanElement>(null);

  useEffect(() => {
    if (direct || value !== undefined || noObserve) return;
    const el = ref.current;
    if (!el) return;
    return counts.observe(el, path, root, setValue);
  }, [counts, path, root, direct, value, noObserve]);

  const className = format === 'dir' ? 'di-meta' : 'tmeta';
  if (direct) {
    return (
      <span className={className} data-count={String(initial)}>
        {format === 'dir' ? `${initial} 篇` : String(initial)}
      </span>
    );
  }
  return (
    <span
      ref={ref}
      className={className}
      data-count={value === undefined ? 'pending' : String(value)}
      data-path={path}
    >
      {value === undefined ? '…' : format === 'dir' ? `${value} 篇` : String(value)}
    </span>
  );
}
