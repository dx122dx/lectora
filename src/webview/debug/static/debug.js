(function () {
  'use strict';

  var KEY = 'lgqm.debug.session';
  var MAX_HISTORY = 200;

  var state = {
    sessionId: null,
    contexts: [],
    current: '',
    busy: false,
    stick: true,
    history: [],
    histIndex: -1,
    draft: ''
  };

  var el = {
    status: document.getElementById('session-status'),
    statusText: document.getElementById('session-text'),
    banner: document.getElementById('auth-banner'),
    scroll: document.getElementById('console-scroll'),
    entries: document.getElementById('entries'),
    empty: document.getElementById('empty-state'),
    jump: document.getElementById('jump-bottom'),
    input: document.getElementById('input'),
    run: document.getElementById('btn-run'),
    help: document.getElementById('btn-help'),
    newBtn: document.getElementById('btn-new'),
    closeBtn: document.getElementById('btn-close'),
    clear: document.getElementById('btn-clear'),
    counter: document.getElementById('counter'),
    ctxList: document.getElementById('ctx-list'),
    ctxForm: document.getElementById('ctx-form'),
    ctxName: document.getElementById('ctx-name'),
    ctxToken: document.getElementById('ctx-token'),
    eye: document.getElementById('btn-eye'),
    side: document.getElementById('side'),
    sideToggle: document.getElementById('btn-side-toggle')
  };

  function ApiError(status, message) {
    this.name = 'ApiError';
    this.status = status;
    this.message = message;
  }
  ApiError.prototype = Object.create(Error.prototype);

  // ---------------------------------------------------------------- transport

  function api(path, body) {
    return fetch(path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      credentials: 'same-origin',
      body: JSON.stringify(body || {})
    }).then(function (res) {
      return res.text().then(function (text) {
        var data = null;
        try { data = text ? JSON.parse(text) : null; } catch (err) { data = null; }
        if (res.status === 401) {
          showAuthBanner();
          throw new ApiError(401, '未授权');
        }
        if (!res.ok) {
          throw new ApiError(res.status,
            (data && data.error) || ('HTTP ' + res.status));
        }
        return data;
      });
    });
  }

  function showAuthBanner() {
    el.banner.hidden = false;
    disconnect('未授权');
  }

  function disconnect(reason) {
    state.sessionId = null;
    state.contexts = [];
    state.current = '';
    sessionStorage.removeItem(KEY);
    el.run.disabled = true;
    el.status.dataset.state = 'off';
    el.statusText.textContent = reason || '未连接';
    renderContexts();
  }

  // ---------------------------------------------------------------- session

  function setSession(data) {
    state.sessionId = data.sessionId;
    state.contexts = data.contexts || [];
    state.current = data.current || '';
    sessionStorage.setItem(KEY, data.sessionId);
    el.banner.hidden = true;
    el.status.dataset.state = 'on';
    el.statusText.textContent = '会话 ' + data.sessionId.slice(0, 8);
    el.run.disabled = false;
    renderContexts();
  }

  function bootstrap() {
    var stored = null;
    try { stored = sessionStorage.getItem(KEY); } catch (err) { stored = null; }
    return api('/debug/api/session', stored ? { sessionId: stored } : {})
      .then(setSession)
      .catch(function (err) {
        if (err.status === 401) return;
        disconnect(err.status === 404 ? '调试已关闭' : '连接失败');
      });
  }

  function newSession() {
    var old = state.sessionId;
    var done = function () {
      disconnect('正在新建…');
      bootstrap();
    };
    if (!old) { done(); return; }
    api('/debug/api/close', { sessionId: old }).then(done).catch(done);
  }

  function closeSession() {
    if (!state.sessionId) return;
    api('/debug/api/close', { sessionId: state.sessionId })
      .catch(function () { /* 已回收也按关闭处理 */ })
      .then(function () {
        disconnect('未连接');
        addSystem('会话已关闭。');
      });
  }

  // ---------------------------------------------------------------- execute

  function execute(override) {
    var code = typeof override === 'string' ? override : el.input.value;
    if (!code.trim() || state.busy) return;
    if (!state.sessionId) {
      bootstrap().then(function () {
        if (state.sessionId) execute(override);
      });
      return;
    }
    state.busy = true;
    setBusy(true);
    pushHistory(code);
    // 命令已发出，输入框清空等下一行；写错了用 ↑ 从历史取回。
    if (override === undefined) {
      el.input.value = '';
      autoGrow();
      updateCounter();
    }
    var entry = addEntry(code);
    el.empty.hidden = true;

    var payload = { sessionId: state.sessionId, code: code, context: state.current };
    var finish = function (data) {
      renderResult(entry, data, code);
      state.busy = false;
      setBusy(false);
    };
    var fail = function (err) {
      renderError(entry, err.message || String(err));
      state.busy = false;
      setBusy(false);
    };

    api('/debug/api/exec', payload).then(finish).catch(function (err) {
      if (err.status !== 410) { fail(err); return; }
      // 会话被回收：静默重建一次再重试，避免用户手动刷新。
      disconnect('会话已回收');
      bootstrap().then(function () {
        if (!state.sessionId) { fail(new Error('会话已回收，请刷新页面')); return; }
        payload.sessionId = state.sessionId;
        payload.context = state.current;
        api('/debug/api/exec', payload).then(finish).catch(fail);
      });
    });
  }

  function setBusy(busy) {
    el.run.dataset.busy = busy ? '1' : '0';
    el.run.disabled = busy || !state.sessionId;
    el.input.disabled = busy;
    el.status.dataset.state = busy ? 'busy' : (state.sessionId ? 'on' : 'off');
    if (busy) el.statusText.textContent = '执行中…';
    else {
      if (state.sessionId) el.statusText.textContent = '会话 ' + state.sessionId.slice(0, 8);
      // 执行完把焦点还给输入框：点了按钮之后直接敲下一行、回车就能继续。
      el.input.focus();
    }
  }

  // ---------------------------------------------------------------- rendering

  function now() {
    var d = new Date();
    function pad(n) { return n < 10 ? '0' + n : '' + n; }
    return pad(d.getHours()) + ':' + pad(d.getMinutes()) + ':' + pad(d.getSeconds());
  }

  function addEntry(code) {
    var entry = document.createElement('div');
    entry.className = 'entry';

    var meta = document.createElement('div');
    meta.className = 'entry-meta';
    var stamp = document.createElement('span');
    stamp.textContent = now();
    meta.appendChild(stamp);
    entry.appendChild(meta);

    var input = document.createElement('div');
    input.className = 'entry-input';
    var caret = document.createElement('span');
    caret.className = 'caret';
    caret.textContent = '›';
    var src = document.createElement('span');
    src.textContent = code;
    input.appendChild(caret);
    input.appendChild(src);
    entry.appendChild(input);

    el.entries.appendChild(entry);
    scrollBottom(true);
    return entry;
  }

  function addSystem(text) {
    var entry = document.createElement('div');
    entry.className = 'entry';
    var block = document.createElement('div');
    block.className = 'block stdout';
    block.textContent = text;
    entry.appendChild(block);
    el.entries.appendChild(entry);
    scrollBottom(true);
  }

  // help 的输出是给人逐行读的，折叠只会让它变成"点开再看"，直接铺开。
  function isHelpCall(code) {
    return /^\s*help\s*\(/.test(code);
  }

  function renderResult(entry, data, code) {
    updateMeta(entry, data.ok, data.durationMs, data.context);
    var expanded = isHelpCall(code);
    if (data.stdout) appendBlock(entry, 'stdout', data.stdout, expanded);
    if (data.value) {
      appendType(entry, data.valueType);
      appendBlock(entry, 'value', data.value, expanded);
    }
    if (data.error) appendBlock(entry, 'error', data.error, expanded);
    scrollBottom(false);
  }

  // 先看清是什么类型，再读内容：类型行贴在返回值框正上方。
  function appendType(entry, name) {
    if (!name) return;
    var tag = document.createElement('div');
    tag.className = 'block-type';
    tag.textContent = name;
    entry.appendChild(tag);
  }

  function renderError(entry, message) {
    updateMeta(entry, false, null);
    appendBlock(entry, 'error', message);
    scrollBottom(false);
  }

  function updateMeta(entry, ok, ms, context) {
    var meta = entry.querySelector('.entry-meta');
    if (!meta) return;
    var flag = document.createElement('span');
    flag.className = ok ? 'ok' : 'bad';
    flag.textContent = ok ? 'ok' : 'error';
    meta.appendChild(flag);
    if (context) {
      var used = document.createElement('span');
      used.className = 'ctx';
      used.textContent = 'ctx=' + context;
      meta.appendChild(used);
    }
    if (typeof ms === 'number') {
      var took = document.createElement('span');
      took.textContent = ms + ' ms';
      meta.appendChild(took);
    }
  }

  function appendBlock(entry, kind, text, expanded) {
    var block = document.createElement('pre');
    block.className = 'block ' + kind;
    block.textContent = text;
    entry.appendChild(block);

    if (expanded) {
      block.classList.add('auto');
      return;
    }
    var lines = text.split('\n').length;
    if (text.length > 4000 || lines > 40) {
      block.classList.add('collapsed');
      var more = document.createElement('span');
      more.className = 'expand';
      more.textContent = '展开全部（' + lines + ' 行）';
      more.addEventListener('click', function () {
        block.classList.remove('collapsed');
        more.remove();
      });
      block.appendChild(more);
    }
  }

  // ---------------------------------------------------------------- scroll

  function scrollBottom(force) {
    if (!force && !state.stick) { el.jump.hidden = false; return; }
    var toEnd = function () { el.scroll.scrollTop = el.scroll.scrollHeight; };
    toEnd();
    // 长行换行/字体加载会让高度晚一帧才稳定，补一次避免停在倒数第二屏。
    if (typeof window.requestAnimationFrame === 'function') {
      window.requestAnimationFrame(toEnd);
    }
    state.stick = true;
    el.jump.hidden = true;
  }

  el.scroll.addEventListener('scroll', function () {
    var gap = el.scroll.scrollHeight - el.scroll.scrollTop - el.scroll.clientHeight;
    state.stick = gap < 48;
    el.jump.hidden = state.stick;
  });
  el.jump.addEventListener('click', function () { scrollBottom(true); });

  // ---------------------------------------------------------------- input

  function autoGrow() {
    el.input.style.height = 'auto';
    var max = Math.floor(window.innerHeight * 0.4);
    el.input.style.height = Math.min(el.input.scrollHeight, max) + 'px';
  }

  function updateCounter() {
    var text = el.input.value;
    var lines = text ? text.split('\n').length : 0;
    el.counter.textContent = lines + ' 行 · ' + text.length + ' 字符';
  }

  el.input.addEventListener('input', function () {
    autoGrow();
    updateCounter();
  });

  // 回车沿用上一行缩进；以冒号结尾的行再多缩一级，省掉手打缩进。
  function autoIndent() {
    if (el.input.selectionStart !== el.input.selectionEnd) return false;
    var pos = el.input.selectionStart;
    var before = el.input.value.slice(0, pos);
    var line = before.slice(before.lastIndexOf('\n') + 1);
    if (!line.trim()) return false;
    var indent = /^[ \t]*/.exec(line)[0];
    if (line.replace(/\s+$/, '').slice(-1) === ':') indent += '\t';
    if (!indent) return false;
    el.input.setRangeText('\n' + indent, pos, pos, 'end');
    autoGrow();
    updateCounter();
    return true;
  }

  el.input.addEventListener('keydown', function (e) {
    if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) {
      e.preventDefault();
      execute();
      return;
    }
    if (e.key === 'Enter' && !e.shiftKey && !e.isComposing && autoIndent()) {
      e.preventDefault();
      return;
    }
    if (e.key === 'ArrowUp' && el.input.selectionStart === 0 &&
        el.input.selectionEnd === 0 && state.history.length) {
      e.preventDefault();
      if (state.histIndex === -1) state.draft = el.input.value;
      state.histIndex = Math.min(state.histIndex + 1, state.history.length - 1);
      el.input.value = state.history[state.history.length - 1 - state.histIndex];
      autoGrow();
      updateCounter();
      return;
    }
    if (e.key === 'ArrowDown' && el.input.selectionStart === el.input.value.length &&
        state.histIndex >= 0) {
      e.preventDefault();
      state.histIndex -= 1;
      el.input.value = state.histIndex === -1
        ? state.draft
        : state.history[state.history.length - 1 - state.histIndex];
      autoGrow();
      updateCounter();
    }
  });

  function pushHistory(code) {
    if (state.history[state.history.length - 1] !== code) {
      state.history.push(code);
      if (state.history.length > MAX_HISTORY) state.history.shift();
    }
    state.histIndex = -1;
    state.draft = '';
  }

  el.run.addEventListener('click', function () { execute(); });

  // [?] 等价于把输入内容交给 help()：空输入就是 help()。
  el.help.addEventListener('click', function () {
    if (state.busy) return;
    var text = el.input.value.trim();
    execute(text ? 'help(' + text + ')' : 'help()');
  });

  el.clear.addEventListener('click', function () {
    el.entries.textContent = '';
    el.empty.hidden = false;
    el.input.value = '';
    autoGrow();
    updateCounter();
    el.input.focus();
  });

  // ---------------------------------------------------------------- contexts

  function renderContexts() {
    el.ctxList.textContent = '';
    if (!state.sessionId) return;
    state.contexts.forEach(function (ctx) {
      var isCurrent = ctx.name === state.current;
      var button = document.createElement('button');
      button.type = 'button';
      button.className = 'ctx-item';
      button.setAttribute('aria-current', isCurrent ? 'true' : 'false');
      button.textContent = ctx.name;
      if (isCurrent) {
        var badge = document.createElement('span');
        badge.className = 'ctx-badge';
        badge.textContent = '当前';
        button.appendChild(badge);
      }
      var kind = document.createElement('span');
      kind.className = 'ctx-kind';
      kind.textContent = ctx.kind + ' · ' + ctx.prefix;
      button.appendChild(kind);
      button.addEventListener('click', function () { selectContext(ctx.name); });
      el.ctxList.appendChild(button);
    });
  }

  function selectContext(name) {
    if (!state.sessionId || name === state.current) return;
    api('/debug/api/contexts/select', { sessionId: state.sessionId, name: name })
      .then(setSession)
      .catch(function (err) { addSystem('切换上下文失败：' + err.message); });
  }

  el.ctxForm.addEventListener('submit', function (e) {
    e.preventDefault();
    if (!state.sessionId) {
      addSystem('请先建立会话。');
      return;
    }
    var name = el.ctxName.value.trim();
    var token = el.ctxToken.value;
    if (!name || !token) return;
    api('/debug/api/contexts', {
      sessionId: state.sessionId,
      name: name,
      token: token
    }).then(function (data) {
      setSession(data);
      el.ctxName.value = '';
      el.ctxToken.value = '';
      addSystem('已注册上下文：' + name + '，用 get_ctx(' +
                JSON.stringify(name) + ') 取用');
    }).catch(function (err) {
      addSystem('注册上下文失败：' + err.message);
    });
  });

  el.eye.addEventListener('click', function () {
    el.ctxToken.type = el.ctxToken.type === 'password' ? 'text' : 'password';
    el.eye.textContent = el.ctxToken.type === 'password' ? '👁' : '🙈';
  });

  // ---------------------------------------------------------------- chrome

  el.newBtn.addEventListener('click', newSession);
  el.closeBtn.addEventListener('click', closeSession);
  el.sideToggle.addEventListener('click', function () {
    var open = el.side.classList.toggle('open');
    el.sideToggle.setAttribute('aria-expanded', open ? 'true' : 'false');
  });

  window.addEventListener('resize', function () {
    autoGrow();
    if (window.innerWidth > 900) el.side.classList.remove('open');
  });

  // ---------------------------------------------------------------- boot

  updateCounter();
  autoGrow();
  bootstrap();
})();
