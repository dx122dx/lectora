#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""调试 REPL 的客户端：只做双向转发，不解析内容。

用法::

    python tools/debug_repl_client.py            # 用缺省管道名
    python tools/debug_repl_client.py repl1      # 对应 --agent:...=repl1

三条连接各管一路：本地 stdin → ``.in``，``.out`` → 本地 stdout，
``.err`` → 本地 stderr。提示符全部由服务端发出，这里照抄；Ctrl+C 转发成
``\\x03``，Ctrl+D 关闭 in 让服务端收尾。

管道名归一化与校验复用 :mod:`debug_repl`，两端规则因此不会走偏。
"""
from __future__ import annotations

import argparse
import sys
import threading
import time
from multiprocessing.connection import Client
from pathlib import Path
from typing import Optional, Sequence, TextIO

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from debug_repl import (DEFAULT_PIPE, STREAMS, clear_lock,  # noqa: E402
                        lock_file, lock_owner, stream_pipes, write_lock)

_MAX_CHUNK = 4 << 20          # 单帧上限，与服务端的单行上限对齐
_CANCEL = b"\x03"             # Ctrl+C
_EOF_CHAR = "\x04"            # Ctrl+D：终端不发 EOF 时把这个字符交上来
_RETRY_INTERVAL = 0.2         # 秒
_SHUTDOWN_GRACE = 2.0         # 关掉 in 之后，等最后几行输出落地


def _connect(address: str, timeout: float):
    """服务端在后台线程起监听，客户端可能先到：重试到超时。

    第一次失败就先说清楚在等什么，不要让人对着空屏幕猜是不是卡死了。
    """
    deadline = time.monotonic() + timeout
    announced = False
    while True:
        try:
            return Client(address)
        except OSError:
            if time.monotonic() >= deadline:
                raise
            if not announced:
                print(f"[debug-repl] 等待 {address}（最多 {timeout:g} 秒）…",
                      file=sys.stderr)
                announced = True
            time.sleep(_RETRY_INTERVAL)


def _pump(conn, stream: TextIO) -> None:
    """一路输出连接 → 本地流，直到对端关闭。"""
    while True:
        try:
            data = conn.recv_bytes(_MAX_CHUNK)
        except (EOFError, OSError):
            return
        stream.write(data.decode("utf-8", "replace"))
        stream.flush()


def _send(conn, payload: bytes) -> bool:
    """发一帧，返回 False 表示对端已关、该收尾了。

    发送期间可能再挨一次 Ctrl+C：那一帧多半已经落进管道，重试一次就够了，
    不能让 ``KeyboardInterrupt`` 逃出循环——那正是连按两次就退出客户端的原因。
    """
    for _ in range(2):
        try:
            conn.send_bytes(payload)
            return True
        except KeyboardInterrupt:
            continue
        except (EOFError, OSError):
            return False
    return False


def _pump_input(conn) -> None:
    """本地 stdin → in 连接；Ctrl+C 转发成中断字节，EOF 则返回。"""
    while True:
        try:
            line = sys.stdin.readline()
        except KeyboardInterrupt:
            # 服务端等输入时它打断当前行，求值时它注入到求值线程，两种语义
            # 都由服务端决定，客户端只负责如实转发。
            if not _send(conn, _CANCEL):
                return
            continue
        except (EOFError, OSError):
            return
        if not line:                       # Ctrl+Z 或真正的 EOF
            return
        text = line.rstrip("\r\n")
        cut = text.find(_EOF_CHAR)
        if cut >= 0:
            # PowerShell 把 Ctrl+D 当普通字符交上来，不是 EOF 信号。
            text = text[:cut]
            if not text:
                return
        if not _send(conn, text.encode("utf-8", "replace")):
            return


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="debug_repl_client.py",
        description="连接 browse 进程内的调试 REPL。")
    parser.add_argument("pipe", nargs="?", default=DEFAULT_PIPE,
                        help=f"管道名（默认 {DEFAULT_PIPE}）")
    parser.add_argument("--timeout", type=float, default=10.0,
                        help="连接等待秒数（默认 10）")
    ns = parser.parse_args(argv)

    try:
        pipes = stream_pipes(ns.pipe)
    except ValueError as exc:
        print(f"管道名无效：{exc}", file=sys.stderr)
        return 2

    server_lock = lock_file(ns.pipe, "server")
    owner = lock_owner(server_lock)
    if owner is None:
        print(f"错误：没有服务端在监听 {pipes['in']} 。", file=sys.stderr)
        return 1

    client_lock = lock_file(ns.pipe, "client")
    busy = lock_owner(client_lock)
    if busy is not None:
        print(f"错误：已有客户端在会话中（PID {busy}）。", file=sys.stderr)
        return 1

    conns = {}
    try:
        for stream in STREAMS:
            conns[stream] = _connect(pipes[stream], ns.timeout)
    except OSError as exc:
        for conn in conns.values():
            conn.close()
        print(f"错误：无法连接 {pipes['in']}：{exc}", file=sys.stderr)
        print("服务端可能正在启动，稍后重试。", file=sys.stderr)
        return 1

    write_lock(client_lock, "client")
    # 横幅走 stderr，stdout 保持纯粹的转发通道。
    print(f"[debug-repl] 已连接 {pipes['in']}（服务端 PID {owner}）；Ctrl+D 退出",
          file=sys.stderr)

    out_thread = threading.Thread(
        target=_pump, args=(conns["out"], sys.stdout), daemon=True)
    err_thread = threading.Thread(
        target=_pump, args=(conns["err"], sys.stderr), daemon=True)
    out_thread.start()
    err_thread.start()

    try:
        _pump_input(conns["in"])
    finally:
        conns["in"].close()
        # 服务端收到 EOF 后会收尾并把剩下的输出写完，等一小会儿再退。
        out_thread.join(timeout=_SHUTDOWN_GRACE)
        for conn in conns.values():
            try:
                conn.close()
            except OSError:
                pass
        clear_lock(client_lock)
    return 0


if __name__ == "__main__":
    # 控制台编码（尤其 GBK）表示不了的字符降级成 "?"，不要抛 UnicodeEncodeError
    for _stream in (sys.stdout, sys.stderr):
        _reconfigure = getattr(_stream, "reconfigure", None)
        if _reconfigure is not None:
            try:
                _reconfigure(errors="replace")
            except (OSError, ValueError):
                pass
    sys.exit(main())
