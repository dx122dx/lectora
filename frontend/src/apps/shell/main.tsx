// SPDX-License-Identifier: AGPL-3.0-only
// SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
/* shell 应用挂载入口。 */

import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import ShellApp from './ShellApp';
import '../../styles/style.css';
import './shell.css';

const rootEl = document.getElementById('root');
if (!rootEl) throw new Error('缺少 #root 挂载节点');
createRoot(rootEl).render(
  <StrictMode>
    <ShellApp />
  </StrictMode>,
);
