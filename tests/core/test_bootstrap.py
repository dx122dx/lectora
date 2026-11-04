# -*- coding: utf-8 -*-
"""Boot：启动参数 → 合法值（绝对路径 / 枚举模式 / 布尔）+ 诊断。"""
from __future__ import annotations

from pathlib import Path

from lectora.core.bootstrap import BOOT_KEYS, Boot, load_boot
from lectora.core.bootstrap.structure import BOOT_FIELDS
from lectora.utils.config.fields import iter_fields


def _boot(root: str | Path, defines: dict[str, str] | None = None) -> Boot:
    return load_boot(defines or {}, default_root=root)


def _texts(boot: Boot) -> str:
    return "\n".join(p.text(strict=True) for p in boot.problems)


class TestSnapshot:
    def test_absolute_root_and_data(self, tmp_path: Path):
        boot = _boot(tmp_path)
        assert boot.snapshot.root == tmp_path.resolve()
        assert boot.snapshot.data == (tmp_path / "data").resolve()

    def test_root_override_absolute(self, tmp_path: Path):
        other = tmp_path / "other"
        boot = _boot(tmp_path / "ignored", {"root": str(other)})
        assert boot.snapshot.root == other.resolve()

    def test_root_override_relative_to_cwd(self, tmp_path: Path):
        boot = _boot(tmp_path, {"root": "sub"})
        assert boot.snapshot.root == (Path.cwd() / "sub").resolve()

    def test_data_relative_to_root(self, tmp_path: Path):
        boot = _boot(tmp_path, {"data": "rel"})
        assert boot.snapshot.data == (tmp_path / "rel").resolve()

    def test_config_file_relative_to_cwd(self, tmp_path: Path):
        boot = _boot(tmp_path, {"config.file": "cfg.json"})
        assert boot.snapshot.config_file == (Path.cwd() / "cfg.json").resolve()

    def test_missing_optional_keys_are_none(self, tmp_path: Path):
        boot = _boot(tmp_path)
        assert boot.snapshot.config_file is None
        assert boot.snapshot.type_mode is None
        assert boot.snapshot.type_strict is None
        assert boot.snapshot.config_fail_fast is False
        assert boot.problems == []

    def test_values_are_legal(self, tmp_path: Path):
        boot = _boot(tmp_path, {"type.mode": "debug", "type.strict": "yes",
                                "config.fail-fast": "on"})
        assert boot.snapshot.type_mode == "debug"
        assert boot.snapshot.type_strict is True
        assert boot.snapshot.config_fail_fast is True

    def test_every_path_is_absolute(self, tmp_path: Path):
        boot = _boot(tmp_path, {"data": "rel", "config.file": "cfg.json"})
        assert boot.snapshot.root.is_absolute()
        assert boot.snapshot.data.is_absolute()
        assert boot.snapshot.config_file is not None
        assert boot.snapshot.config_file.is_absolute()


class TestInvalid:
    def test_empty_root_falls_back(self, tmp_path: Path):
        boot = _boot(tmp_path, {"root": ""})
        assert boot.snapshot.root == tmp_path.resolve()
        assert "-D" not in _texts(boot) and "路径不能为空" in _texts(boot)

    def test_empty_data_falls_back(self, tmp_path: Path):
        boot = _boot(tmp_path, {"data": ""})
        assert boot.snapshot.data == (tmp_path / "data").resolve()
        assert "data" in _texts(boot)

    def test_bad_mode_falls_back_to_none(self, tmp_path: Path):
        boot = _boot(tmp_path, {"type.mode": "nope"})
        assert boot.snapshot.type_mode is None
        assert "未知的类型检查模式" in _texts(boot)

    def test_bad_strict_falls_back_to_none(self, tmp_path: Path):
        """缺席与 False 不等价：非法值回落成 None，不覆盖 typecheck 状态。"""
        boot = _boot(tmp_path, {"type.strict": "garbage"})
        assert boot.snapshot.type_strict is None
        assert "需要布尔值" in _texts(boot)

    def test_bad_fail_fast_falls_back_to_false(self, tmp_path: Path):
        boot = _boot(tmp_path, {"config.fail-fast": "garbage"})
        assert boot.snapshot.config_fail_fast is False
        assert "需要布尔值" in _texts(boot)

    def test_empty_values_are_unset(self, tmp_path: Path):
        boot = _boot(tmp_path, {"config.file": "", "type.mode": "",
                                "type.strict": ""})
        assert boot.snapshot.config_file is None
        assert boot.snapshot.type_mode is None
        assert boot.snapshot.type_strict is None
        assert boot.problems == []


class TestDeclaration:
    def test_boot_keys_derive_from_table(self):
        assert BOOT_KEYS == tuple(BOOT_FIELDS)

    def test_every_key_has_description(self):
        for key, field in iter_fields(BOOT_FIELDS):
            assert field.description, ".".join(key)

    def test_no_relative_paths_in_snapshot(self, tmp_path: Path):
        boot = _boot(tmp_path, {"root": ".", "data": "."})
        for value in (boot.snapshot.root, boot.snapshot.data):
            assert value.is_absolute()
