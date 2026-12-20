# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""源更新的 INFO / WARNING 摘要（lectora/pipeline/source.py）。

验证默认日志级别（INFO）下就能看出「谁在跑、跑完了没、哪些源失败」：

- ``download_source``：开始 / 完成两条 INFO，且带 ``[ns:name]`` 前缀；
- ``download_source`` 失败：只有开始，没有完成；
- ``update_sources``：批次开始 / 收尾汇总（成功数、失败数、点名失败源），
  失败源另有 WARNING。

``build_steps`` / ``run_steps`` 替换为假实现：本文件只关心日志内容。
"""
from __future__ import annotations
from lectora.core.session import Session

import logging
from types import SimpleNamespace
from typing import Any, Iterator

import pytest

from lectora.utils.log_scope import install
from lectora.components.module.policy import ParallelPolicy
from lectora.components.pipeline.source import SourceSpec, download_source
from lectora.components.pipeline.source_update import update_sources
from lectora.components.content.component import LibraryComponent
from lectora.components.task.component import TaskComponent


@pytest.fixture
def logs() -> Iterator[list[logging.LogRecord]]:
    """把 ``reader.*`` 的 INFO 及以上日志收进列表（挂 filter 后带标签前缀）。"""
    captured: list[logging.LogRecord] = []

    class _Collect(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            captured.append(record)

    logger = logging.getLogger("reader")
    handler = _Collect(level=logging.INFO)
    prev = logger.level
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    install()                    # 让 handler 带上作用域标签
    try:
        yield captured
    finally:
        logger.removeHandler(handler)
        logger.setLevel(prev)


def _texts(logs: list[logging.LogRecord], level: int) -> list[str]:
    return [r.getMessage() for r in logs if r.levelno == level]


@pytest.fixture
def fake_pipeline(monkeypatch):
    """``build_steps`` / ``run_steps`` 假实现；``fail_names`` 里的源名抛错。"""
    import lectora.components.pipeline.source as mod

    fail_names: set[str] = set()
    ran: list[tuple[str, str]] = []

    def _build(_pipeline_def, *, modules=None):
        # 带 manifest 才能通过 ``_can_parallel`` 的独占检查
        return [(SimpleNamespace(manifest=SimpleNamespace(
            parallel=ParallelPolicy(mode="raw"))), {})]

    def _run(_steps, ctx, initial=None, *, cancel=None, jobs=0):
        ran.append((ctx.source_ns, ctx.source_name))
        if ctx.source_name in fail_names:
            raise RuntimeError("接口 404")
        return None

    monkeypatch.setattr(mod, "build_steps", _build)
    monkeypatch.setattr(mod, "run_steps", _run)
    return SimpleNamespace(fail_names=fail_names, ran=ran)


def _source(ns: str, name: str, path: str) -> SourceSpec:
    return {"id": name, "namespace": ns, "path": path,
            "pipeline": [{"module": "builtin:noop", "params": {}}]}


def test_download_source_logs_begin_and_end(app_env, logs, fake_pipeline,
                                            cli_token):
    app_env()
    n_dir, n_md = download_source(_source("ns", "src", "Demo"), _vfs(),
                                 parent_token=cli_token)
    assert (n_dir, n_md) == (0, 0)

    infos = _texts(logs, logging.INFO)
    assert any(m.startswith("[ns:src] 开始更新") for m in infos), infos
    assert any(m.startswith("[ns:src] 更新完成") for m in infos), infos
    # 标签在完成之后已退出，不泄漏到后续日志
    assert not any(m.startswith("[ns:src]") and "批量" in m for m in infos)


def test_download_source_failure_has_no_completion(app_env, logs, fake_pipeline,
                                                   cli_token):
    app_env()
    fake_pipeline.fail_names.add("src")
    with pytest.raises(RuntimeError):
        download_source(_source("ns", "src", "Demo"), _vfs(),
                        parent_token=cli_token)
    infos = _texts(logs, logging.INFO)
    assert any("开始更新" in m for m in infos)
    assert not any("更新完成" in m for m in infos)


def test_update_sources_summarizes(app_env, logs, fake_pipeline, cli_token):
    app_env()
    fake_pipeline.fail_names.add("bad")
    sources = [_source("ns", "good", "Good"), _source("ns", "bad", "Bad")]
    results = update_sources(sources, _vfs(), jobs=2,
                             parent_token=cli_token)

    assert set(results) == {"good", "bad"}
    assert results["bad"][2] is not None

    infos = _texts(logs, logging.INFO)
    assert any("批量更新开始：共 2 个源" in m for m in infos), infos
    assert any("批量更新结束：成功 1 失败 1" in m for m in infos), infos
    assert any("失败源：bad" in m for m in infos), infos

    warns = _texts(logs, logging.WARNING)
    assert any("bad" in m and "404" in m for m in warns), warns


def test_update_sources_all_ok_has_no_failed_list(app_env, logs, fake_pipeline,
                                                  cli_token):
    app_env()
    update_sources([_source("ns", "a", "A")], _vfs(), jobs=1,
                   parent_token=cli_token)
    infos = _texts(logs, logging.INFO)
    assert any("批量更新结束：成功 1 失败 0" in m for m in infos), infos
    assert not any("失败源" in m for m in infos), infos


def test_update_sources_creates_tasks(app_env, fake_pipeline, cli_token):
    """每源一个 Task（key = 源 id），结束后状态落在门面里。"""

    app_env()
    update_sources([_source("ns", "src", "Demo")], _vfs(), jobs=1,
                   parent_token=cli_token)
    task = Session.current().get[TaskComponent]().get("source", "src")
    assert task is not None
    assert task.snapshot["state"] == "done"


def test_update_sources_timeout_reports_failure(app_env, fake_pipeline,
                                                monkeypatch, cli_token):
    """timeout 到点置取消并记失败；协作式语义下不等待线程被杀。"""
    import time

    import lectora.components.pipeline.source as mod

    def _slow(_steps, _ctx, initial=None, *, cancel=None, jobs=0):
        time.sleep(0.3)

    monkeypatch.setattr(mod, "run_steps", _slow)
    app_env()
    source = _source("ns", "slow", "Slow")
    source["_timeout"] = 0.05
    results = update_sources([source], _vfs(), jobs=1,
                             parent_token=cli_token)
    err = results["slow"][2]
    assert err is not None and "超时" in str(err)


def _vfs():
    """content 目录（app_env 已建）对应的 VFS。"""
    
    return Session.current().get[LibraryComponent]().vfs
