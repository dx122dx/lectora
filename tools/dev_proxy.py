#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""前端调试代理 agent：在 browse 进程之外额外拉起 vite 开发服务器。

用法（在仓库根）::

    python agent.py --agent:tools/dev_proxy.py browse
    python agent.py --agent:tools/dev_proxy.py=5174 browse

``premain`` 校验依赖；``agentmain`` 等 Session 就绪后从程序配置读出后端端口，
注入 ``LECTORA_DEV_PROXY_TARGET`` 再启动 vite。vite 自身的输出直接继承终端，
代理地址由 vite 打印，本 agent 不额外占用一行。

末尾 ``=PORT`` 只覆盖 vite 的监听端口；后端端口始终取自程序配置与 ``--port``。
"""
from __future__ import annotations

import atexit
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parent.parent
FRONTEND = ROOT / "frontend"

_SESSION_TIMEOUT = 10.0
_SESSION_POLL = 0.05


def parse_vite_port(args: str) -> Optional[int]:
    """agent 参数：空 = vite 自选端口；否则为 1-65535 的监听端口。"""
    text = args.strip()
    if not text:
        return None
    if not text.isdigit():
        raise ValueError(f"vite 端口必须是数字，得到 {args!r}")
    port = int(text)
    if not 1 <= port <= 65535:
        raise ValueError(f"vite 端口超出范围：{port}")
    return port


def backend_port_from_argv(argv: Optional[list[str]] = None) -> Optional[int]:
    """取 browse 的 ``--port`` 覆盖；agent 不改写 sys.argv，原始命令行仍在。"""
    tokens = list(sys.argv if argv is None else argv)
    for i, token in enumerate(tokens):
        if token == "--port" and i + 1 < len(tokens) and tokens[i + 1].isdigit():
            return int(tokens[i + 1])
        if token.startswith("--port=") and token[7:].isdigit():
            return int(token[7:])
    return None


def premain(args: str) -> None:
    """校验参数与前端依赖；抛异常即本 agent 被启动器跳过。"""
    parse_vite_port(args)
    if shutil.which("pnpm") is None:
        raise RuntimeError("未找到 pnpm，无法启动前端调试代理")
    if not (FRONTEND / "node_modules").is_dir():
        raise RuntimeError(f"前端依赖未安装：{FRONTEND}（先运行 pnpm install）")


def _wait_backend(timeout: float) -> tuple[str, int]:
    """等 Session 就绪，读出后端 host/port 与 ``--port`` 覆盖后的真实端口。"""
    from lectora.core.session import Session
    from lectora.components.plugin.component import PluginViewComponent

    deadline = time.monotonic() + timeout
    while True:
        try:
            session = Session.current()
            raw = session.get[PluginViewComponent]().settings.load(
                "lectora.webview")
            host = str(raw.get("host") or "127.0.0.1")
            port = int(raw.get("port") or 8000)
            override = backend_port_from_argv()
            return host, (override if override is not None else port)
        except Exception:
            if time.monotonic() >= deadline:
                raise RuntimeError("等待 Session 就绪超时，未启动前端调试代理")
            time.sleep(_SESSION_POLL)


def _terminate(proc: subprocess.Popen[bytes]) -> None:
    """主进程退出时收掉 vite 及其子进程（pnpm 之下还有 node）。"""
    if proc.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       check=False)
    else:
        os.killpg(proc.pid, signal.SIGTERM)


def agentmain(args: str) -> None:
    """后台拉起 vite；端口取自程序配置，vite 输出直接继承终端。"""
    vite_port = parse_vite_port(args)
    try:
        host, backend_port = _wait_backend(_SESSION_TIMEOUT)
    except Exception as exc:
        print(f"[dev_proxy] {exc}", file=sys.stderr, flush=True)
        return

    env = os.environ.copy()
    env["LECTORA_DEV_PROXY_TARGET"] = f"http://{host}:{backend_port}"
    pnpm = shutil.which("pnpm")
    if pnpm is None:
        print("[dev_proxy] 未找到 pnpm，未启动前端调试代理",
              file=sys.stderr, flush=True)
        return
    cmd = [pnpm, "dev", "--host", host]
    if vite_port is not None:
        cmd += ["--port", str(vite_port), "--strictPort"]
    proc = subprocess.Popen(cmd, cwd=str(FRONTEND), env=env,
                            start_new_session=(os.name != "nt"))
    atexit.register(_terminate, proc)
