# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""SourceCatalog：惰性加载、缓存、错误语义、reset。

关注点：缓存只读一次文件、坏配置不抛而是记在 ``error()``、``reset()`` 后重新
加载、只读路径不建 ``content/``。
"""
from __future__ import annotations

import json
from pathlib import Path

from tests.support import make_config
from lectora.components.config import AppConfig
from lectora.components.catalog import SourceCatalog


def _write(root: Path, items) -> Path:
    data = root / "data"
    data.mkdir(exist_ok=True)
    p = data / "sources.json"
    p.write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")
    return p


def test_loads_once_and_caches(tmp_path, monkeypatch):
    _write(tmp_path, [{"id": "a"}])
    import lectora.components.catalog.views as mod

    real = mod.collect_sources
    calls: list[int] = []

    def counting(files, registry=None):
        calls.append(1)
        return real(files, registry)

    monkeypatch.setattr(mod, "collect_sources", counting)
    cat = SourceCatalog(make_config(root=tmp_path))
    assert [s.id for s in cat.sources()] == ["a"]
    assert [s.id for s in cat.sources()] == ["a"]
    assert len(calls) == 1
    assert cat.error() is None


def test_bad_config_recorded_not_raised(tmp_path):
    p = tmp_path / "data" / "sources.json"
    p.parent.mkdir()
    p.write_text("{ not json", encoding="utf-8")

    cat = SourceCatalog(make_config(root=tmp_path))
    assert cat.sources() == []
    assert cat.error() is not None

    p.write_text(json.dumps([{"id": "ok"}]), encoding="utf-8")
    assert cat.sources() == []                 # 缓存未失效
    cat.reset()
    assert [s.id for s in cat.sources()] == ["ok"]
    assert cat.error() is None


def test_reset_reloads_sources(tmp_path):
    _write(tmp_path, [{"id": "a"}])
    cat = SourceCatalog(make_config(root=tmp_path))
    assert [s.id for s in cat.sources()] == ["a"]

    _write(tmp_path, [{"id": "b"}])
    assert [s.id for s in cat.sources()] == ["a"]      # 命中缓存
    cat.reset()
    assert [s.id for s in cat.sources()] == ["b"]


def test_readonly_does_not_create_content(tmp_path):
    _write(tmp_path, [{"id": "a"}])
    SourceCatalog(make_config(root=tmp_path)).sources()
    assert not (tmp_path / "content").exists()
