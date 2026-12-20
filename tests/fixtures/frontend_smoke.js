// SPDX-License-Identifier: AGPL-3.0-only
// SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
// 前端冒烟检查（纯 node 内置能力，无 npm 依赖）：
//   1) 核对 index.html 的模块入口与 import map 占位，且没有 classic 脚本标签；
//   2) 从 app/main.js 沿逻辑说明符遍历模块图：引用必须存在、全部模块可达；
//   3) 逐个模块做 ESM 语法校验（复制到临时 .mjs 后 `node --check`，不执行）。
'use strict';

const fs = require('fs');
const os = require('os');
const path = require('path');
const { spawnSync } = require('child_process');

if (!process.argv[2]) {
  console.error('用法: node frontend_smoke.js <repo-root>');
  process.exit(2);
}
const ROOT = path.resolve(process.argv[2]);
const STATIC = path.join(ROOT, 'src', 'lectora', 'webview', 'static');
const APP = path.join(STATIC, 'app');
const INDEX = path.join(STATIC, 'index.html');

const problems = [];
function fail(msg) { problems.push(msg); }

function walk(dir, out) {
  for (const ent of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, ent.name);
    if (ent.isDirectory()) walk(full, out);
    else if (ent.name.endsWith('.js')) out.push(full);
  }
  return out;
}

const moduleFiles = fs.existsSync(APP) ? walk(APP, []) : [];
const modules = new Map();
for (const f of moduleFiles) {
  const rel = path.relative(STATIC, f).split(path.sep).join('/');
  modules.set(rel, fs.readFileSync(f, 'utf8'));
}
if (!modules.size) fail('static/app 下没有模块文件');

// 1) 首页入口与 import map
const html = fs.readFileSync(INDEX, 'utf8');
if (!html.includes('<script type="importmap">')) fail('index.html 缺少 importmap');
if (!/__LECTORA_IMPORT_MAP__|\"imports\"/.test(html)) fail('index.html 缺少 import map 内容');
const classic = /<script\s+src="\/static\/[^"]+"><\/script>/.test(html);
if (classic) fail('index.html 仍有 classic 脚本标签');
if (!/<script\s+type="module"\s+src="\/static\/app\/main\.js"><\/script>/.test(html))
  fail('index.html 缺少唯一模块入口 /static/app/main.js');

// 2) 模块图遍历
const importRe = /^\s*import\s+(?:[^'"\n]*?\s+from\s+)?['"]([^'"]+)['"]/gm;
function importsOf(code) {
  const out = [];
  let m;
  importRe.lastIndex = 0;
  while ((m = importRe.exec(code)) !== null) out.push(m[1]);
  return out;
}
const graph = new Map();
for (const [rel, code] of modules) {
  const deps = importsOf(code);
  graph.set(rel, deps);
  for (const dep of deps) {
    if (!dep.startsWith('app/')) fail(rel + ' 用了非逻辑说明符 import：' + dep);
    if (!modules.has(dep)) fail(rel + ' 引用了不存在的模块：' + dep);
  }
}
if (modules.has('app/main.js')) {
  const seen = new Set();
  const stack = ['app/main.js'];
  while (stack.length) {
    const cur = stack.pop();
    if (seen.has(cur)) continue;
    seen.add(cur);
    for (const dep of graph.get(cur) || []) {
      if (modules.has(dep)) stack.push(dep);
    }
  }
  for (const rel of modules.keys()) {
    if (!seen.has(rel)) fail('模块未被入口可达：' + rel);
  }
} else {
  fail('缺少入口模块 app/main.js');
}

// 3) 语法检查（临时 .mjs，不执行）
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'reader-smoke-'));
try {
  for (const [rel, code] of modules) {
    const file = path.join(tmp, rel.replace(/\//g, '_') + '.mjs');
    fs.writeFileSync(file, code, 'utf8');
    const proc = spawnSync(process.execPath, ['--check', file], { encoding: 'utf8' });
    if (proc.status !== 0) {
      fail('语法错误 ' + rel + '：' + (proc.stderr || proc.stdout || '').trim());
    }
  }
} finally {
  fs.rmSync(tmp, { recursive: true, force: true });
}

if (problems.length) {
  console.error('前端冒烟检查未通过：');
  problems.forEach(function (p) { console.error('  - ' + p); });
  process.exit(1);
}
console.log('前端冒烟检查通过：' + modules.size + ' 个模块，入口可达且语法正常');
