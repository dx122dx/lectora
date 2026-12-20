import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import { fileURLToPath } from 'node:url';

const staticDir = fileURLToPath(new URL('../src/lectora/webview/static', import.meta.url));
const proxyTarget = process.env.LECTORA_DEV_PROXY_TARGET ?? 'http://127.0.0.1:8000';

export default defineConfig(({ command }) => ({
  plugins: [react()],
  base: command === 'build' ? '/static/' : '/',
  build: {
    outDir: staticDir,
    emptyOutDir: true,
    assetsDir: 'assets',
  },
  server: {
    proxy: {
      '/api': proxyTarget,
      '/tasks': proxyTarget,
    },
  },
}));
