# -*- coding: utf-8 -*-
"""SourceCatalog：惰性加载、缓存、错误语义、reset，以及与 AppContext 的委托关系。

关注点：缓存只读一次文件、坏配置不抛而是记在 ``error()``、``reset()`` 后重新
加载、只读路径不建 ``content/``。
"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

from src.content.vfs import VFS
from src.core.app_context import AppContext
from src.core.config import AppConfig
from src.core.source_catalog import SourceCatalog


def _write(root: Path, items) -> Path:
    data = root / "data"
    data.mkdir(exist_ok=True)
    p = data / "sources.json"
    p.write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")
    return p


def test_loads_once_and_caches(tmp_path, monkeypatch):
    _write(tmp_path, [{"id": "a"}])
    import src.core.source_catalog as mod

    real = mod.collect_sources
    calls: list[int] = []

    def counting(files, registry=None):
        calls.append(1)
        return real(files, registry)

    monkeypatch.setattr(mod, "collect_sources", counting)
    cat = SourceCatalog(AppConfig(root=tmp_path))
    assert [s.id for s in cat.sources()] == ["a"]
    assert [s.id for s in cat.sources()] == ["a"]
    assert len(calls) == 1
    assert cat.error() is None


def test_bad_config_recorded_not_raised(tmp_path):
    p = tmp_path / "data" / "sources.json"
    p.parent.mkdir()
    p.write_text("{ not json", encoding="utf-8")

    cat = SourceCatalog(AppConfig(root=tmp_path))
    assert cat.sources() == []
    assert cat.error() is not None

    p.write_text(json.dumps([{"id": "ok"}]), encoding="utf-8")
    assert cat.sources() == []                 # 缓存未失效
    cat.reset()
    assert [s.id for s in cat.sources()] == ["ok"]
    assert cat.error() is None


def test_app_context_delegates(tmp_path):
    _write(tmp_path, [{"id": "a"}])
    config = AppConfig(root=tmp_path)
    ctx = AppContext(
        data_dir=tmp_path / "data", assets_dir=tmp_path / "assets",
        lock_dir=tmp_path / "data" / "lock", tasks_dir=tmp_path / "tasks",
        vfs=VFS(tmp_path / "content"), lib=cast(Any, SimpleNamespace()),
        config=config,
    )
    assert [s.id for s in ctx.sources()] == ["a"]
    assert ctx.sources_error() is None
    assert ctx.require_sources()[0].id == "a"

    _write(tmp_path, [{"id": "b"}])
    assert [s.id for s in ctx.sources()] == ["a"]      # 命中缓存
    ctx.reload()
    assert [s.id for s in ctx.sources()] == ["b"]


def test_readonly_does_not_create_content(tmp_path):
    _write(tmp_path, [{"id": "a"}])
    SourceCatalog(AppConfig(root=tmp_path)).sources()
    assert not (tmp_path / "content").exists()
