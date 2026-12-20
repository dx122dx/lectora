# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""AppConfig.snapshot：配置快照（运行时 SimpleNamespace、唯一存储）。"""
from __future__ import annotations

from pathlib import Path

import pytest

from tests.support import make_config
from lectora.components.config import ALL_FIELDS, AppConfig


@pytest.fixture
def cfg(tmp_path: Path) -> AppConfig:
    return make_config(root=tmp_path)


def _walk(snapshot, path):
    node = snapshot
    for seg in path:
        node = getattr(node, seg.replace("-", "_"))
    return node


class TestSnapshotShape:
    def test_every_field_present(self, cfg: AppConfig):
        """FIELDS 的每个路径都能取到（取不到即 AttributeError）。"""
        for path, _ in ALL_FIELDS:
            _walk(cfg.snapshot, path)

    def test_kebab_to_underscore(self, cfg: AppConfig, tmp_path: Path):
        assert cfg.snapshot.export_config == [
            (tmp_path / "data" / "exports.json").resolve()]
        assert cfg.snapshot.tasks.product_ttl == 86400.0
        assert cfg.snapshot.export.warm_images is True
        assert cfg.snapshot.server.auth.asking_code.shown_in_console is True

    def test_top_level_leaves(self, cfg: AppConfig, tmp_path: Path):
        assert cfg.snapshot.content == (tmp_path / "content").resolve()
        assert cfg.snapshot.assets == (tmp_path / "assets").resolve()
        assert cfg.snapshot.sources == [
            (tmp_path / "data" / "sources.json").resolve()]

    def test_section_names_are_underscored(self, cfg: AppConfig):
        assert not hasattr(cfg.snapshot, "export-config")

    def test_snapshot_is_the_store(self, cfg: AppConfig):
        """快照不是副本：改它就是改配置值（不存在第二份状态）。"""
        cfg.snapshot.tasks.product_ttl = 1
        assert cfg.snapshot.tasks.product_ttl == 1


class TestFieldTable:
    def test_attribute_paths_unique(self):
        """路径里的 ``-`` 归一成 ``_`` 后，属性路径不得撞车（快照会静默覆盖）。"""
        names = [".".join(seg.replace("-", "_") for seg in path)
                 for path, _ in ALL_FIELDS]
        assert len(names) == len(set(names))
