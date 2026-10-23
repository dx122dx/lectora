# -*- coding: utf-8 -*-
"""cfg.tree：嵌套 attr-like 配置快照（运行时 SimpleNamespace）。"""
from __future__ import annotations

from pathlib import Path

import pytest

from src.core.config import ALL_FIELDS, AppConfig


@pytest.fixture
def cfg(tmp_path: Path) -> AppConfig:
    return AppConfig(root=tmp_path)


def _walk(tree, path):
    node = tree
    for seg in path:
        node = getattr(node, seg.replace("-", "_"))
    return node


class TestTreeShape:
    def test_nested_access(self, cfg: AppConfig):
        assert cfg.tree.server.auth.token_ttl == cfg.server_auth_token_ttl

    def test_kebab_to_underscore(self, cfg: AppConfig):
        assert cfg.tree.export_config == cfg.export_config_files
        assert cfg.tree.tasks.product_ttl == cfg.tasks_product_ttl
        assert cfg.tree.export.warm_images is cfg.export_warm_images
        assert cfg.tree.server.auth.asking_code.shown_in_console is True

    def test_top_level_leaves(self, cfg: AppConfig):
        assert cfg.tree.content == cfg.content_dir
        assert cfg.tree.assets == cfg.assets_dir
        assert cfg.tree.sources == cfg.sources_files

    def test_every_field_present(self, cfg: AppConfig):
        for path, f in ALL_FIELDS:
            assert _walk(cfg.tree, path) == getattr(cfg, f.name), path

    def test_section_names_are_underscored(self, cfg: AppConfig):
        assert not hasattr(cfg.tree, "export-config")


class TestTreeSnapshot:
    def test_scalar_change_does_not_write_back(self, cfg: AppConfig):
        cfg.tree.tasks.product_ttl = 1
        assert cfg.tasks_product_ttl == 86400.0

    def test_list_is_deep_copied(self, cfg: AppConfig):
        cfg.tree.sources.append(Path("x"))
        assert Path("x") not in cfg.sources_files


class TestFieldTable:
    def test_attribute_paths_unique(self):
        """id 里的 ``-`` 归一成 ``_`` 后，属性路径不得撞车（树会静默覆盖）。"""
        names = [".".join(seg.replace("-", "_") for seg in path)
                 for path, _ in ALL_FIELDS]
        assert len(names) == len(set(names))
