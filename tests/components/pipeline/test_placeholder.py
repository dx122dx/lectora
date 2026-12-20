# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""placeholder runner：VFS.read 触发 → 落盘 → 二次 read 不再触发。"""
from __future__ import annotations

from pathlib import Path

import pytest

from lectora.components.content.vfs import VFS
from lectora.components.content.model import Chapter

_PLACEHOLDER_MD = """---
title: 占位标题
author: 某某
tags:
- 同人
pipeline: placeholder/pipeline-abc.json
pipeline_params:
  0:
    url: https://example.com/x
---

（正文尚未加载）
"""


def test_placeholder_triggers_runner(tmp_content: Path):
    vfs = VFS(tmp_content)
    calls: list[tuple[str, str]] = []

    def runner(chapter: Chapter, work_dir: str) -> None:
        calls.append((chapter.rel, work_dir))
        vfs.update(work_dir, {
            "type": "chapter",
            "title": "真实标题",
            "body": "真实正文",
        }, force=True)

    vfs.set_runner(runner)
    vfs.update("A/1", _PLACEHOLDER_MD, force=True)

    ch = vfs.read("A/1")
    assert ch is not None
    assert calls == [("A/1", "A/1")]

    assert ch.title == "真实标题"
    assert "真实正文" in ch.body

    assert "pipeline" not in ch.meta
    assert "pipeline_params" not in ch.meta

    assert ch.meta.get("author") == "某某"
    assert ch.meta.get("tags") == ["同人"]


def test_second_read_no_runner(tmp_content: Path):
    vfs = VFS(tmp_content)
    calls: list[str] = []

    def runner(chapter: Chapter, work_dir: str) -> None:
        calls.append(work_dir)
        vfs.update(work_dir, {"type": "chapter", "title": "T", "body": "x"},
                   force=True)

    vfs.set_runner(runner)
    vfs.update("A/1", _PLACEHOLDER_MD, force=True)

    vfs.read("A/1")
    vfs.read("A/1")
    vfs.read("A/1")
    assert len(calls) == 1


def test_no_pipeline_no_runner(tmp_content: Path):
    vfs = VFS(tmp_content)

    def runner(chapter: Chapter, work_dir: str) -> None:
        raise AssertionError("无 pipeline 时不应触发 runner")

    vfs.set_runner(runner)
    vfs.update("A/1", "---\ntitle: 普通\n---\n\n正文", force=True)
    ch = vfs.read("A/1")
    assert ch is not None
    assert ch.title == "普通"
    assert "pipeline" not in ch.meta


def test_runner_exception_propagates(tmp_content: Path):
    vfs = VFS(tmp_content)

    def runner(chapter: Chapter, work_dir: str) -> None:
        raise RuntimeError("boom")

    vfs.set_runner(runner)
    vfs.update("A/1", _PLACEHOLDER_MD, force=True)

    with pytest.raises(RuntimeError, match="boom"):
        vfs.read("A/1")


def test_load_false_skips_runner(tmp_content: Path):
    vfs = VFS(tmp_content)
    calls: list[str] = []

    def runner(chapter: Chapter, work_dir: str) -> None:
        calls.append(work_dir)

    vfs.set_runner(runner)
    vfs.update("A/1", _PLACEHOLDER_MD, force=True)

    ch = vfs.read("A/1", load=False)
    assert ch is not None
    assert calls == []
    assert ch.meta.get("pipeline")