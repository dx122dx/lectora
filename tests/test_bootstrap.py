# -*- coding: utf-8 -*-
"""引导期：Boot 的数据归一与路径解析。"""
from __future__ import annotations

from pathlib import Path

from src.core.bootstrap import Boot
from src.paths import resolve_data_dir, resolve_root


class TestBootData:
    def test_default_root_is_normalized(self):
        boot = Boot(default_root=str(Path("~")))
        assert isinstance(boot.default_root, Path)
        assert "~" not in str(boot.default_root)

    def test_missing_boot_keys_are_none(self):
        boot = Boot(default_root=Path.cwd())
        assert boot.root is None
        assert boot.data is None
        assert boot.type_mode is None
        assert boot.type_strict is None
        assert boot.config_fail_fast is None
        assert boot.config_file is None


class TestResolve:
    def test_default_root_and_data(self, tmp_path: Path):
        boot = Boot(default_root=tmp_path)
        assert resolve_root(boot) == tmp_path.resolve()
        assert resolve_data_dir(boot) == (tmp_path / "data").resolve()

    def test_root_override(self, tmp_path: Path):
        boot = Boot(default_root=tmp_path / "ignored", root=str(tmp_path))
        assert resolve_root(boot) == tmp_path.resolve()

    def test_data_override_absolute(self, tmp_path: Path):
        other = tmp_path / "mydata"
        boot = Boot(default_root=tmp_path, data=str(other))
        assert resolve_data_dir(boot) == other.resolve()

    def test_data_relative_to_root(self, tmp_path: Path):
        boot = Boot(default_root=tmp_path, data="rel")
        assert resolve_data_dir(boot) == (tmp_path / "rel").resolve()
