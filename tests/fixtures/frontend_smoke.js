// 前端冒烟检查（纯 node 内置能力，无 npm 依赖）：
//   1) 按 index.html 中 <script src> 的出现顺序，逐个做语法校验；
//   2) 用最小 DOM 桩把全部脚本按同样顺序整体载入 —— 顶层 const/let 重名
//      会直接抛 SyntaxError，跨文件引用缺失会在载入时暴露；
//   3) 核对 index.html 的引用与 static/ 目录里的 js 文件双向一致。
'use strict';

const fs = require('fs');
const path = require('path');
const vm = require('vm');

if (!process.argv[2]) {
  console.error('用法: node frontend_smoke.js <repo-root>');
  process.exit(2);
}
const ROOT = path.resolve(process.argv[2]);
const STATIC = path.join(ROOT, 'src', 'lectora', 'webview', 'static');
const INDEX = path.join(STATIC, 'index.html');

const problems = [];
function fail(msg) { problems.push(msg); }

function scriptSrcs() {
  const html = fs.readFileSync(INDEX, 'utf8');
  const out = [];
  const re = /<script\s+src="\/static\/([^"]+)"><\/script>/g;
  let m;
  while ((m = re.exec(html)) !== null) out.push(m[1]);
  return out;
}

function makeEl(id) {
  return {
    id: id || '',
    dataset: {},
    style: { setProperty() {}, removeProperty() {}, getPropertyValue() { return ''; } },
    classList: {
      add() {}, remove() {}, toggle() {}, contains() { return false; }
    },
    addEventListener() {},
    removeEventListener() {},
    setAttribute() {},
    removeAttribute() {},
    getAttribute() { return null; },
    querySelectorAll() { return []; },
    querySelector() { return makeEl('q'); },
    closest() { return null; },
    get firstElementChild() { return makeEl('first'); },
    get lastElementChild() { return makeEl('last'); },
    children: [],
    appendChild() {}, remove() {}, focus() {}, blur() {},
    scrollIntoView() {},
    getBoundingClientRect() { return { top: 0, left: 0, width: 0, height: 0 }; },
    getClientRects() { return []; },
    get offsetWidth() { return 340; },
    get offsetHeight() { return 0; },
    get offsetParent() { return null; },
    get clientWidth() { return 0; },
    get clientHeight() { return 0; },
    textContent: '',
    innerHTML: '',
    value: '',
    disabled: false,
    checked: false,
  };
}

function makeContext() {
  const document = {
    currentScript: null,
    body: makeEl('body'),
    documentElement: makeEl('html'),
    hidden: false,
    getElementById(id) { return makeEl(id); },
    querySelectorAll() { return []; },
    querySelector() { return null; },
    addEventListener() {},
    removeEventListener() {},
    createElement(tag) { return makeEl(tag); },
  };
  const window = {
    document,
    matchMedia() {
      return { matches: false, addEventListener() {}, addListener() {} };
    },
    addEventListener() {},
    crypto: { getRandomValues(a) { return a; } },
    requestAnimationFrame() { return 0; },
    setTimeout() { return 0; },
    clearTimeout() {},
    setInterval() { return 0; },
    clearInterval() {},
  };
  window.window = window;
  const sandbox = {
    window,
    document,
    self: window,
    console: { log() {}, info() {}, warn() {}, error() {}, debug() {} },
    localStorage: { getItem() { return null; }, setItem() {}, removeItem() {} },
    crypto: window.crypto,
    fetch() { return new Promise(function () {}); },
    setTimeout: window.setTimeout,
    clearTimeout: window.clearTimeout,
    setInterval: window.setInterval,
    clearInterval: window.clearInterval,
    requestAnimationFrame: window.requestAnimationFrame,
    IntersectionObserver: class {
      observe() {} unobserve() {} disconnect() {}
    },
    URLSearchParams,
    Uint8Array,
    ArrayBuffer,
    Date,
    Math,
    JSON,
    Promise,
  };
  sandbox.globalThis = sandbox;
  return vm.createContext(sandbox);
}

const srcs = scriptSrcs();
if (!srcs.length) fail('index.html 里没有找到 /static/*.js 引用');

const onDisk = fs.readdirSync(STATIC).filter(function (f) {
  return f.endsWith('.js');
}).sort();

srcs.forEach(function (f) {
  if (!onDisk.includes(f)) fail('index.html 引用了不存在的文件：' + f);
});
onDisk.forEach(function (f) {
  if (!srcs.includes(f)) fail('static/ 里的 ' + f + ' 没有被 index.html 引用');
});

const ctx = makeContext();
srcs.forEach(function (f) {
  const file = path.join(STATIC, f);
  if (!fs.existsSync(file)) return;
  const code = fs.readFileSync(file, 'utf8');
  try {
    new vm.Script(code, { filename: f });
  } catch (e) {
    fail('语法错误 ' + f + '：' + e.message);
    return;
  }
  try {
    vm.runInContext(code, ctx, { filename: f });
  } catch (e) {
    fail('载入失败 ' + f + '：' + e.message + ' | ' + String(e.stack || '').split('\n').slice(0, 4).join(' / '));
  }
});

if (problems.length) {
  console.error('前端冒烟检查未通过：');
  problems.forEach(function (p) { console.error('  - ' + p); });
  process.exit(1);
}
console.log('前端冒烟检查通过：' + srcs.length + ' 个脚本，语法与按序载入均正常');
