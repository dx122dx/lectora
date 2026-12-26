// SPDX-License-Identifier: AGPL-3.0-only
// SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import { generatedAttributes } from './vite.generated.ts';
import { fileURLToPath } from 'node:url';

const proxyTarget = process.env.LECTORA_DEV_PROXY_TARGET ?? 'http://127.0.0.1:8000';

export default defineConfig({
  root: fileURLToPath(new URL('./src/apps/reader', import.meta.url)),
  plugins: [react(), generatedAttributes()],
  base: './',
  build: {
    outDir: fileURLToPath(
      new URL(
        '../src/lectora/builtin_plugins/lectora.webview.reader/static',
        import.meta.url,
      ),
    ),
    emptyOutDir: true,
    assetsDir: 'assets',
  },
  server: {
    proxy: {
      '/api': proxyTarget,
    },
  },
});
