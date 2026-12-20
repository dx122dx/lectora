#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""调试 REPL 的 agent 实现：在 browse 进程内对活对象求值。

作为仓库根 ``agent.py`` 的 agent 挂载::

    python agent.py --agent:tools/debug_repl.py=repl1 browse
    python tools/debug_repl_client.py repl1

``premain`` 校验管道名，``agentmain`` 在独立 daemon 线程里监听并服务。

三条命名管道各管一路，客户端只做转发，不解析内容::

    <name>.in    客户端 → 服务端：用户敲的一行
    <name>.out   服务端 → 客户端：提示符、正常输出、``input()`` 的提示
    <name>.err   服务端 → 客户端：异常与 traceback

提示符由服务端发出，客户端照抄，不需要知道一轮何时结束。``input()`` 的提示
走 out，然后从 in 读一行。in 上的单字节 ``\\x03`` 表示 Ctrl+C：等待输入时它
丢弃当前行，求值时它被注入成 :class:`KeyboardInterrupt` 打断语句。

模块顶层只依赖标准库：客户端会 ``import`` 本模块复用 :func:`normalize_pipe_name`
与 :func:`stream_pipes`，不能在这里触发 ``lectora`` 的 import hook。
"""
from __future__ import annotations

import builtins
import code
import contextlib
import ctypes
import json
import os
import sys
import tempfile
import threading
import time
import traceback
from multiprocessing.connection import Listener
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Iterator, Optional

#: 未指定管道名时的缺省值；客户端不传参时用同一个名字。
DEFAULT_PIPE = "reader-debug-repl"

#: 三条流的后缀，顺序即 accept / connect 的顺序。
STREAMS = ("in", "out", "err")

_PIPE_PREFIX = "\\\\.\\pipe\\"
_BAD_CHARS = set('\\/:*?"<>|')
_MAX_LINE = 4 << 20           # 单行上限 4 MiB
_CANCEL = b"\x03"             # 客户端按了 Ctrl+C
_EOF = b"\x04"                # 客户端按了 Ctrl+D（或它误把这字节送了上来）


# --------------------------------------------------------------------------- #
# 管道名
# --------------------------------------------------------------------------- #

def normalize_pipe_name(raw: str) -> str:
    """归一化成 ``\\\\.\\pipe\\<name>``；空串取缺省名。

    非法字符 → :class:`ValueError`（``premain`` 里让启动器跳过本 agent）。
    """
    name = (raw or "").strip() or DEFAULT_PIPE
    if name.lower().startswith(_PIPE_PREFIX.lower()):
        name = name[len(_PIPE_PREFIX):]
    if not name:
        raise ValueError("管道名为空")
    bad = sorted({ch for ch in name if ch in _BAD_CHARS or ord(ch) < 32})
    if bad:
        raise ValueError(f"管道名含非法字符：{''.join(bad)}（{name!r}）")
    return _PIPE_PREFIX + name


def stream_pipes(raw: str) -> dict[str, str]:
    """把用户给的名字派生成本次会话的三条管道路径。"""
    base = normalize_pipe_name(raw)
    return {stream: f"{base}.{stream}" for stream in STREAMS}


# --------------------------------------------------------------------------- #
# lock 文件
# --------------------------------------------------------------------------- #

#: lock 放在系统临时目录，不污染工作目录；管道名做文件名，不同名称互不干扰。
_LOCK_DIR = Path(tempfile.gettempdir()) / "reader-debug-repl"


def lock_file(raw: str, role: str) -> Path:
    """``<临时目录>/reader-debug-repl/<name>.<role>.lock``。"""
    name = normalize_pipe_name(raw)[len(_PIPE_PREFIX):]
    return _LOCK_DIR / f"{name}.{role}.lock"


def _alive(pid: int) -> bool:
    """PID 是否仍存活：Windows 用 OpenProcess，其余平台发 0 号信号。"""
    if pid <= 0:
        return False
    if os.name == "nt":
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(0x1000, False, pid)    # QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        kernel32.CloseHandle(handle)
        return True
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def lock_owner(path: Path) -> Optional[int]:
    """读出仍存活的持有者 PID；文件缺失、内容损坏或进程已死都返回 ``None``。

    崩溃残留的 lock 靠 PID 判活自然失效，不需要额外的清理机制。
    """
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    pid = data.get("pid") if isinstance(data, dict) else None
    if not isinstance(pid, int) or not _alive(pid):
        return None
    return pid


def write_lock(path: Path, role: str) -> None:
    """记录本进程占住了这个角色；写失败只告警，不影响通道本身。"""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"pid": os.getpid(), "role": role,
                                    "time": time.time()}), encoding="utf-8")
    except OSError as exc:
        _warn(f"lock 写入失败（{path}）：{exc}")


def clear_lock(path: Path) -> None:
    """只删自己写的 lock，别把别人的删了。"""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if isinstance(data, dict) and data.get("pid") == os.getpid():
        try:
            path.unlink()
        except OSError:
            pass


def premain(args: str) -> None:
    """主程序启动前校验参数；非法时抛异常，启动器会跳过本 agent。"""
    stream_pipes(args)


# --------------------------------------------------------------------------- #
# 求值
# --------------------------------------------------------------------------- #

class _Terminal:
    """一路会话的三条连接，外加给标准流用的文件语义替身。

    任一方向写失败就直接断开引用：对端已经走了，后续读写都按 EOF 处理，
    不让求值线程跟着抛。
    """

    def __init__(self) -> None:
        self._in: Optional[Any] = None
        self._out: Optional[Any] = None
        self._err: Optional[Any] = None
        self._pending: list[bytes] = []
        self.stdout = _Stream(self, to_err=False)
        self.stderr = _Stream(self, to_err=True)
        self.stdin = _InStream(self)

    def attach(self, conn_in: Any, conn_out: Any, conn_err: Any) -> None:
        self._in, self._out, self._err = conn_in, conn_out, conn_err
        self._pending.clear()

    def detach(self) -> None:
        self._in = self._out = self._err = None
        self._pending.clear()

    def send(self, to_err: bool, data: str) -> None:
        conn = self._err if to_err else self._out
        if conn is None:
            return
        try:
            conn.send_bytes(data.encode("utf-8", "replace"))
        except (OSError, ValueError):
            self.detach()

    def prompt(self, text: str) -> None:
        self.send(False, text)

    def read_line(self) -> str:
        """从 in 读一行；对端关闭 → :class:`EOFError`，``\\x03`` → 中断。"""
        while True:
            if self._pending:
                data = self._pending.pop(0)
            else:
                conn = self._in
                if conn is None:
                    raise EOFError("没有客户端连接")
                try:
                    data = conn.recv_bytes(_MAX_LINE)
                except (EOFError, OSError) as exc:
                    raise EOFError(str(exc)) from exc
            if data == _CANCEL:
                raise KeyboardInterrupt
            if data == _EOF:
                raise EOFError("客户端发送了 EOF")
            return data.decode("utf-8", "replace").rstrip("\r\n")

    def poll_cancel(self, timeout: float) -> bool:
        """在 ``timeout`` 内窥探 in；返回是否收到 Ctrl+C。

        求值期间由会话线程调用：中断字节要立刻交给求值线程，普通行进待处理
        队列等下一次 ``read_line``，与真实终端的输入缓冲一致。
        """
        conn = self._in
        if conn is None:
            raise EOFError("没有客户端连接")
        while conn.poll(timeout):
            try:
                data = conn.recv_bytes(_MAX_LINE)
            except (EOFError, OSError) as exc:
                self.detach()
                raise EOFError(str(exc)) from exc
            if data == _CANCEL:
                return True
            if data == _EOF:
                raise EOFError("客户端发送了 EOF")
            self._pending.append(data)
            timeout = 0.0            # 已确认有数据，后续帧不要继续累积等待
        return False

    def drain_cancels(self) -> int:
        """丢掉 in 里排队的 Ctrl+C，返回丢弃个数。

        连按多次时第一次已经打断了语句，剩下的一次性清掉；否则它们会在
        恢复后逐条被 ``read_line`` 读到，每一条都白换一行提示符。
        """
        conn = self._in
        dropped = 0
        while conn is not None and conn.poll():
            try:
                data = conn.recv_bytes(_MAX_LINE)
            except (EOFError, OSError):
                self.detach()
                break
            if data == _CANCEL:
                dropped += 1
            elif data == _EOF:
                self.detach()        # 下一次 read_line 会以 EOF 收尾
                break
            else:
                self._pending.append(data)
        return dropped

    def read_input(self, prompt: str = "") -> str:
        """``builtins.input`` 的实现：先发提示，再等一行。"""
        self.prompt(prompt)
        return self.read_line()


class _Stream:
    """``sys.stdout`` / ``sys.stderr`` 的替身：写一次即发一帧。"""

    def __init__(self, term: _Terminal, to_err: bool) -> None:
        self._term = term
        self._to_err = to_err

    def write(self, data: str) -> None:
        self._term.send(self._to_err, data)

    def flush(self) -> None:
        """写入即发送，没有需要冲刷的缓冲。"""

    def isatty(self) -> bool:
        """自报 TTY：rich / colorama 据此决定是否输出 ANSI。

        这里没有真实终端，但字节会被客户端原样转发；返回 False 会让这些库
        把输出降级成纯文本，显色与否交给客户端终端判断更准确。
        """
        return True


class _InStream:
    """``sys.stdin`` 的替身：``readline()`` 从 in 管道取一行。

    ``read()`` 只取一行而不是读到 EOF，否则会一直等到对端关闭。
    """

    def __init__(self, term: _Terminal) -> None:
        self._term = term

    def readline(self, *_args: Any) -> str:
        try:
            return self._term.read_line() + "\n"
        except (EOFError, KeyboardInterrupt):
            return ""

    def read(self, *_args: Any) -> str:
        return self.readline()

    def isatty(self) -> bool:
        return True


class _ReplConsole(code.InteractiveConsole):
    """``InteractiveConsole`` 的一份实现：输出直接进终端流，不落缓冲区。"""

    def __init__(self, namespace: dict[str, Any], term: _Terminal) -> None:
        super().__init__(locals=namespace, filename="<debug-repl>")
        self._term = term

    def attach(self, term: _Terminal) -> None:
        """重连时把输出改到新会话上。"""
        self._term = term

    def write(self, data: str) -> None:
        self._term.send(False, data)

    def flush(self) -> None:
        """``InteractiveConsole`` 不带 ``flush``，而 rich 写完会调用它。"""

    def isatty(self) -> bool:
        return True


def _namespace() -> dict[str, Any]:
    """构造求值命名空间：活对象直接取，未就绪就抛 ``SessionError``。

    ``agentsShared`` 是 ``agent.py`` 注入的跨 agent 共享命名空间，其调试私有
    子空间同时以 ``shared`` 预置（与 exec 通道一致）。
    """
    from lectora.core.session import Session        # 延迟导入：顶层不碰 lectora
    from lectora.components.config.component import ConfigComponent
    from lectora.components.content.component import LibraryComponent
    from lectora.components.task.component import TaskComponent

    session = Session.current()
    ns: dict[str, Any] = {
        "session": session,
        "lib": session.get[LibraryComponent](),
        "tasks": session.get[TaskComponent](),
        "config": session.get[ConfigComponent](),
    }
    agents_shared = globals().get("agentsShared")
    if agents_shared is not None:
        ns["agentsShared"] = agents_shared
        ns["shared"] = agents_shared.__dict__.setdefault(
            "_debugging_shared_namespace", SimpleNamespace())
    return ns


_console_lock = threading.Lock()
_console_cache: Optional[_ReplConsole] = None


def get_console(term: _Terminal) -> _ReplConsole:
    """进程级复用同一个控制台：重连后已定义的变量与导入仍然在。"""
    global _console_cache
    with _console_lock:
        if _console_cache is None:
            _console_cache = _ReplConsole(_namespace(), term)   # 构建失败不缓存
        else:
            _console_cache.attach(term)
        return _console_cache


def _write_through(text: str, *_args: Any) -> None:
    """``pydoc.pager`` 的替身：直接写当前的 ``sys.stdout``。

    标准实现会 ``subprocess.Popen`` 一个分页器，子进程继承的是进程真实的
    fd 1，绕过了这里替换过的 ``sys.stdout``——``help(obj)`` 的长文本因此会
    跑到 browse 自己的终端上，``help()`` 的交互模式反倒正常。

    ``*_args`` 兼容签名差异：3.15 起 ``pager`` 多了一个标题参数。
    """
    sys.stdout.write(text)


@contextlib.contextmanager
def _bound(term: _Terminal) -> Iterator[None]:
    """把标准流与 ``input()`` 接到本次会话上。

    ``sys.stdin`` 指向 in 管道而不是 browse 的真实终端，直接读它的库不会再
    阻塞在别人的键盘上；``builtins.input`` 指向 :meth:`_Terminal.read_input`，
    ``help()`` 这类交互式库因此能在客户端里正常往返。两者都是进程级替换，
    但求值线程独占窗口期，主线程此时阻塞在 ``serve_forever()``。
    """
    import pydoc                                  # 延迟导入：客户端 import 本模块时不必拉进它

    old_out, old_err, old_in = sys.stdout, sys.stderr, sys.stdin
    old_input = builtins.input
    old_pager = pydoc.pager
    sys.stdout = term.stdout                     # type: ignore[assignment]
    sys.stderr = term.stderr                     # type: ignore[assignment]
    sys.stdin = term.stdin                       # type: ignore[assignment]
    builtins.input = term.read_input
    pydoc.pager = _write_through
    try:
        yield
    finally:
        pydoc.pager = old_pager
        builtins.input = old_input
        sys.stdout, sys.stderr, sys.stdin = old_out, old_err, old_in


_POLL_INTERVAL = 0.05         # 求值期间窥探中断字节的间隔（秒）

_ASYNC_EXC = ctypes.pythonapi.PyThreadState_SetAsyncExc


def _raise_in_thread(ident: int) -> bool:
    """把 :class:`KeyboardInterrupt` 注入目标线程，返回是否命中。

    ``PyThreadState_SetAsyncExc`` 只在目标线程下次回到字节码边界时才抛：
    纯 Python 循环会立刻停下，阻塞在 C 扩展（``time.sleep``、网络 IO、管道
    写满时的 ``send_bytes``）里的调用要等它自己返回，所以中断不是即时的。
    """
    count = _ASYNC_EXC(ctypes.c_ulong(ident), ctypes.py_object(KeyboardInterrupt))
    if count > 1:
        # 命中多份线程状态说明标识失效，撤销注入比留下悬空异常安全。
        _ASYNC_EXC(ctypes.c_ulong(ident), None)
        return False
    return count > 0


class _Evaluation(threading.Thread):
    """在独立线程里执行一行，好让会话线程还能读到 Ctrl+C。

    ``InteractiveConsole.push`` 是同步调用，直接在会话线程里跑的话语句不结束
    就没人读 in 管道，中断字节只能堆到下一轮。放进子线程后，会话线程轮询管道
    即可把中断注入回来。
    """

    def __init__(self, console: _ReplConsole, line: str, term: _Terminal) -> None:
        super().__init__(name="debug-repl-eval", daemon=True)
        self._console = console
        self._line = line
        self._term = term
        self.more = False
        self._ident: Optional[int] = None
        self._finished = threading.Event()

    def run(self) -> None:
        self._ident = threading.get_ident()
        try:
            # 只在求值期间接管标准流：等待输入时 browse 自己的输出仍走原终端。
            with _bound(self._term):
                self.more = self._console.push(self._line)
        except SystemExit as exc:        # runcode 对 SystemExit 是 re-raise
            # 不能让它结束监听线程，但也不能装作什么都没发生：写清楚是被忽略了。
            self._console.resetbuffer()
            self._console.write(f"SystemExit({exc.code!r}) 已忽略：调试通道继续\n")
        except KeyboardInterrupt:
            self._console.resetbuffer()
            self._console.write("\nKeyboardInterrupt\n")
        except BaseException:            # noqa: BLE001
            # 注入的异常可能落在 push 之外，兜住它，别让线程带着栈静默消失。
            self._term.send(True, traceback.format_exc())
        finally:
            self._finished.set()

    def finished(self) -> bool:
        return self._finished.is_set()

    def interrupt(self) -> None:
        ident = self._ident
        if ident is not None and not self._finished.is_set():
            _raise_in_thread(ident)


def _run_line(console: _ReplConsole, line: str, term: _Terminal) -> bool:
    """执行一行并返回 ``more``；期间盯着 in 管道转发中断。"""
    job = _Evaluation(console, line, term)
    job.start()
    interrupted = False
    try:
        while not job.finished():
            # poll_cancel 每次都会把字节取走，所以连按产生的多余中断在这里
            # 就地消失；只有第一次真的注入，否则异常会排队等着砸后面的清理代码。
            if term.poll_cancel(_POLL_INTERVAL) and not interrupted:
                job.interrupt()
                term.prompt("\n")
                interrupted = True
    except EOFError:
        # 客户端已经断开：求值线程是 daemon，让它自己收尾即可。
        return False
    job.join()
    if interrupted:
        term.drain_cancels()         # 收尾瞬间挤进来的那几个
    return job.more


def _session(term: _Terminal) -> None:
    """在一组连接上跑交互循环，直到对端关闭。

    提示符由这里发出，客户端只负责显示：``>>>`` 收新语句，``...`` 继续缩进。
    """
    console = get_console(term)
    # 控制台是进程级复用的（变量要留下），但没写完的块属于上一条会话：
    # 它们会在下一次 resume 时被拼进新输入，凭空造出语法错误。
    console.resetbuffer()
    more = False
    while True:
        term.prompt("... " if more else ">>> ")
        try:
            line = term.read_line()
        except KeyboardInterrupt:
            # 中断只丢弃当前这一行；已输入的缩进块一并作废。``^C`` 由终端
            # 自己回显，这里只补一个换行，免得出现 ``^C^C``。
            console.resetbuffer()
            term.prompt("\n")
            more = False
            term.drain_cancels()         # 连按多次只换一次行
            continue
        except EOFError:
            return
        more = _run_line(console, line, term)


# --------------------------------------------------------------------------- #
# 监听
# --------------------------------------------------------------------------- #

def _warn(message: str) -> None:
    print(f"[debug-repl] {message}", file=sys.stderr)


def _open_listeners(pipes: dict[str, str]) -> dict[str, Any]:
    """按 in/out/err 的顺序建三条监听；任何一条失败就全部关掉。"""
    opened: dict[str, Any] = {}
    try:
        for stream in STREAMS:
            opened[stream] = Listener(pipes[stream])
    except OSError:
        for listener in opened.values():
            listener.close()
        raise
    return opened


def _run_session(term: _Terminal) -> None:
    """跑一次会话；Session 未就绪等异常只结束本次连接，监听继续。"""
    try:
        _session(term)
    except Exception:                # noqa: BLE001
        term.send(True, traceback.format_exc())


def agentmain(args: str) -> None:
    """在独立 daemon 线程里监听；任何失败都只影响本 agent。"""
    pipes = stream_pipes(args)
    lock = lock_file(args, "server")

    owner = lock_owner(lock)
    if owner is not None:
        _warn(f"同名实例已在本进程外监听（PID {owner}），本 agent 跳过")
        return

    try:
        listeners = _open_listeners(pipes)
    except OSError as exc:
        _warn(f"调试通道未建立（{normalize_pipe_name(args)}）：{exc}")
        # 同名管道已被占用时，Windows 报的是 WinError 5，字面看像权限问题。
        _warn("同名管道可能已被占用，换一个管道名再试")
        return

    write_lock(lock, "server")
    _warn(f"已监听 {normalize_pipe_name(args)}（in/out/err 三条）")
    _warn("Ctrl+C 在客户端按：它作为中断发给 REPL，不影响 browse")
    try:
        while True:
            conns: dict[str, Any] = {}
            try:
                for stream in STREAMS:
                    conns[stream] = listeners[stream].accept()
            except (EOFError, OSError):
                for conn in conns.values():
                    conn.close()
                continue                        # 单次 accept 失败不终止监听
            term = _Terminal()
            term.attach(conns["in"], conns["out"], conns["err"])
            try:
                _run_session(term)
            finally:
                term.detach()
                for conn in conns.values():
                    conn.close()
    finally:
        clear_lock(lock)
        for listener in listeners.values():
            listener.close()


__all__ = [
    "DEFAULT_PIPE",
    "STREAMS",
    "normalize_pipe_name",
    "stream_pipes",
    "premain",
    "agentmain",
]
