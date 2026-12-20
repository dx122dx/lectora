# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""dev_proxy agent：vite 端口参数、后端端口读取、进程清理。"""
from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
DEV_PROXY = ROOT / "tools" / "dev_proxy.py"


def _load_agent():
    name = "_dev_proxy_probe"
    spec = importlib.util.spec_from_file_location(name, DEV_PROXY)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("args,expected", [
    ("", None),
    ("5174", 5174),
    (" 5174 ", 5174),
])
def test_parse_vite_port_ok(args: str, expected: int | None) -> None:
    proxy = _load_agent()
    assert proxy.parse_vite_port(args) == expected


@pytest.mark.parametrize("args", ["abc", "0", "65536", "-1", "1.5"])
def test_parse_vite_port_rejects_bad(args: str) -> None:
    proxy = _load_agent()
    with pytest.raises(ValueError):
        proxy.parse_vite_port(args)


@pytest.mark.parametrize("argv,expected", [
    (["agent.py", "browse"], None),
    (["agent.py", "browse", "--port", "8765"], 8765),
    (["agent.py", "browse", "--port=9001"], 9001),
    (["agent.py", "browse", "--port", "bad"], None),
])
def test_backend_port_from_argv(argv: list[str], expected: int | None) -> None:
    proxy = _load_agent()
    assert proxy.backend_port_from_argv(argv) == expected


def _fake_session_module(config: object) -> SimpleNamespace:
    class GetProxy:
        def __getitem__(self, _):
            return lambda: config

    class FakeSession:
        @staticmethod
        def current():
            return SimpleNamespace(get=GetProxy())

    return SimpleNamespace(Session=FakeSession)


def test_wait_backend_prefers_cli_port(monkeypatch) -> None:
    proxy = _load_agent()
    config = SimpleNamespace(
        snapshot=SimpleNamespace(
            server=SimpleNamespace(host="127.0.0.1", port=8000)))

    monkeypatch.setattr(proxy, "backend_port_from_argv", lambda: 8765)
    monkeypatch.setitem(sys.modules, "lectora.core.session",
                        _fake_session_module(config))
    monkeypatch.setitem(sys.modules, "lectora.components.config.component",
                        SimpleNamespace(ConfigComponent=object))

    host, port = proxy._wait_backend(0.1)
    assert (host, port) == ("127.0.0.1", 8765)


def test_wait_backend_uses_config_port(monkeypatch) -> None:
    proxy = _load_agent()
    config = SimpleNamespace(
        snapshot=SimpleNamespace(
            server=SimpleNamespace(host="0.0.0.0", port=9002)))

    monkeypatch.setattr(proxy, "backend_port_from_argv", lambda: None)
    monkeypatch.setitem(sys.modules, "lectora.core.session",
                        _fake_session_module(config))
    monkeypatch.setitem(sys.modules, "lectora.components.config.component",
                        SimpleNamespace(ConfigComponent=object))

    host, port = proxy._wait_backend(0.1)
    assert (host, port) == ("0.0.0.0", 9002)


def test_wait_backend_timeout(monkeypatch) -> None:
    proxy = _load_agent()
    monkeypatch.setattr(proxy, "_SESSION_POLL", 0.01)

    class NeverReady:
        @staticmethod
        def current():
            raise RuntimeError("not ready")

    monkeypatch.setitem(sys.modules, "lectora.core.session",
                        SimpleNamespace(Session=NeverReady))
    monkeypatch.setitem(sys.modules, "lectora.components.config.component",
                        SimpleNamespace(ConfigComponent=object))

    with pytest.raises(RuntimeError, match="超时"):
        proxy._wait_backend(0.03)


def test_agentmain_spawns_vite_with_env(monkeypatch) -> None:
    proxy = _load_agent()
    captured: dict = {}

    class FakeProc:
        def poll(self):
            return None

    def fake_popen(cmd, **kwargs):
        captured["cmd"] = cmd
        captured["kwargs"] = kwargs
        return FakeProc()

    monkeypatch.setattr(proxy, "_wait_backend", lambda _: ("127.0.0.1", 8765))
    monkeypatch.setattr(proxy.shutil, "which", lambda _: "C:/tools/pnpm.cmd")
    monkeypatch.setattr(proxy.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(proxy.atexit, "register", lambda *a: None)

    proxy.agentmain("5174")

    assert captured["cmd"] == \
        ["C:/tools/pnpm.cmd", "dev", "--host", "127.0.0.1",
         "--port", "5174", "--strictPort"]
    assert captured["kwargs"]["env"]["LECTORA_DEV_PROXY_TARGET"] == \
        "http://127.0.0.1:8765"
    assert captured["kwargs"]["cwd"] == str(proxy.FRONTEND)


def test_agentmain_without_port_lets_vite_choose(monkeypatch) -> None:
    proxy = _load_agent()
    captured: dict = {}

    class FakeProc:
        def poll(self):
            return None

    monkeypatch.setattr(proxy, "_wait_backend", lambda _: ("127.0.0.1", 8000))
    monkeypatch.setattr(proxy.shutil, "which", lambda _: "C:/tools/pnpm.cmd")
    monkeypatch.setattr(proxy.subprocess, "Popen",
                        lambda cmd, **kw: (captured.update(cmd=cmd), FakeProc())[1])
    monkeypatch.setattr(proxy.atexit, "register", lambda *a: None)

    proxy.agentmain("")

    assert captured["cmd"] == ["C:/tools/pnpm.cmd", "dev", "--host", "127.0.0.1"]


def test_terminate_windows_uses_taskkill(monkeypatch) -> None:
    proxy = _load_agent()
    monkeypatch.setattr(proxy.os, "name", "nt")
    calls: list = []
    monkeypatch.setattr(proxy.subprocess, "run",
                        lambda *a, **kw: calls.append((a, kw)))
    proc = SimpleNamespace(pid=1234, poll=lambda: None)

    proxy._terminate(proc)

    assert calls[0][0][0] == ["taskkill", "/PID", "1234", "/T", "/F"]


def test_terminate_skips_finished_process() -> None:
    proxy = _load_agent()
    proc = SimpleNamespace(pid=1234, poll=lambda: 0)
    proxy._terminate(proc)  # 不应抛异常
