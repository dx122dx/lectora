# -*- coding: utf-8 -*-
"""受限路径对象：根内读写、越界拒绝、不泄露真实位置。

以及它对交互面的收口：assets 句柄无 ``.name``、JSON 视图无磁盘路径、
插件上下文的 ``repr`` 不含内层对象、目录载荷在管线边界被包装。
"""
from __future__ import annotations

import io
from pathlib import Path
from typing import Any, cast

import pytest

from src.core.pathjail import PathJail, SafeHandle, make_jail, real_path
from src.core.types import BUILTIN_DIRECTORIES, Bundle, validate
from src.json_file import JsonFile
from src.module.context import ModuleContext, PluginContext


def _ctx(**kwargs: Any) -> ModuleContext:
    """本组用例只看上下文门面，vfs / http 传空即可。"""
    kwargs.setdefault("vfs", cast(Any, None))
    kwargs.setdefault("http", cast(Any, None))
    return ModuleContext(**kwargs)


@pytest.fixture()
def jail(tmp_path: Path) -> PathJail:
    (tmp_path / "sub").mkdir()
    (tmp_path / "a.txt").write_text("hello", encoding="utf-8")
    (tmp_path / "sub" / "b.txt").write_text("world", encoding="utf-8")
    return make_jail(tmp_path)


class TestPathJail:
    def test_relative_surface_only(self, jail: PathJail):
        child = jail / "a.txt"
        assert str(child) == "a.txt"
        assert repr(child) == "PathJail('a.txt')"
        assert not hasattr(child, "__fspath__")
        assert not hasattr(child, "path")

    def test_no_slot_carries_root(self, jail: PathJail):
        """对象上没有能拼出根的槽位：真实路径只在模块级注册表。"""
        assert type(jail).__slots__ == ("__weakref__",)
        assert not hasattr(jail, "__dict__")
        assert "a.txt" not in repr(jail)

    def test_private_names_unreachable(self, jail: PathJail):
        """下划线名字一律 AttributeError：``_real`` 之类的内部入口不可读。"""
        for name in ("_real", "_split_root", "_root", "_ENTRIES", "_key"):
            assert not hasattr(jail, name)

    def test_cannot_reconstruct_root(self, jail: PathJail, tmp_path: Path):
        """拿到 ``type(obj)`` 也造不出指向别处的实例（构造需要宿主凭据）。"""
        with pytest.raises(TypeError):
            type(jail)(Path(tmp_path.anchor))

    def test_read_write(self, jail: PathJail):
        (jail / "c.txt").write_text("x", encoding="utf-8")
        assert (jail / "c.txt").read_text(encoding="utf-8") == "x"
        assert (jail / "a.txt").read_bytes() == b"hello"

    def test_iter_and_glob(self, jail: PathJail):
        assert [p.name for p in jail.iterdir()] == ["a.txt", "sub"]
        assert [str(p) for p in jail.rglob("*.txt")] == ["a.txt", "sub/b.txt"]
        assert [str(p) for p in sorted(jail.rglob("*.txt"))] == [
            "a.txt", "sub/b.txt"]

    def test_dotdot_and_absolute_rejected(self, jail: PathJail):
        with pytest.raises(PermissionError):
            jail / ".."
        with pytest.raises(PermissionError):
            jail / "/etc/passwd"

    def test_symlink_escape_rejected(self, jail: PathJail, tmp_path: Path):
        outside = tmp_path.parent / "outside.txt"
        outside.write_text("secret", encoding="utf-8")
        link = real_path(jail) / "link.txt"
        try:
            link.symlink_to(outside)
        except (OSError, NotImplementedError):
            pytest.skip("当前平台不支持创建符号链接")
        assert [p.name for p in jail.rglob("*.txt")] == ["a.txt", "b.txt"]
        with pytest.raises(PermissionError):
            (jail / "link.txt").read_text(encoding="utf-8")

    def test_save_stream(self, jail: PathJail):
        src = io.BytesIO(b"chunk" * 1000)
        assert (jail / "dst.bin").save_stream(src) == 5000
        assert (jail / "dst.bin").read_bytes() == b"chunk" * 1000

    def test_real_path_roundtrip(self, jail: PathJail):
        assert real_path(jail / "a.txt") == real_path(jail) / "a.txt"


class TestSafeHandle:
    def test_no_name(self, jail: PathJail):
        handle = (jail / "a.txt").open("rb")
        assert isinstance(handle, SafeHandle)
        assert not hasattr(handle, "name")
        assert "a.txt" in repr(handle) and str(real_path(jail)) not in repr(handle)
        with handle as f:
            assert f.read() == b"hello"
        assert handle.closed

    def test_iterates_lines(self, jail: PathJail):
        (jail / "lines.txt").write_text("a\nb\n", encoding="utf-8")
        with (jail / "lines.txt").open("r") as f:
            assert list(f) == ["a\n", "b\n"]

    def test_size_keeps_position(self, jail: PathJail):
        """``size`` 与读写位置无关：插件不必自己 seek 到末尾再算。"""
        with (jail / "a.txt").open("rb") as f:
            f.seek(2)
            assert f.size == 5
            assert f.read() == b"llo"

    def test_closes_raw_and_hides_it(self, jail: PathJail):
        handle = (jail / "a.txt").open("rb")
        assert handle.read() == b"hello"
        handle.close()
        assert handle.closed
        with pytest.raises(ValueError):
            handle.read()


class TestSurfaces:
    def test_json_file_hides_path(self, tmp_path: Path):
        f = JsonFile.from_file(tmp_path / "c.json")
        assert str(tmp_path) not in repr(f)

    def test_plugin_context_repr_hides_inner(self, tmp_path: Path):
        ctx = _ctx(temp_dir=tmp_path, access_token="secret-token")
        ctx.source_ns = "ns"
        ctx.source_name = "name"
        text = repr(PluginContext(ctx))
        assert "secret-token" not in text
        assert text == "PluginContext(ns:name)"

    def test_plugin_context_temp_dir_is_jailed(self, tmp_path: Path):
        ctx = _ctx(temp_dir=tmp_path)
        assert isinstance(PluginContext(ctx).temp_dir, PathJail)

    def test_plugin_context_temp_dir_absent(self):
        assert PluginContext(_ctx()).temp_dir is None


class TestDirectoriesContract:
    def test_pathjail_accepted(self, jail: PathJail):
        b = Bundle(data=jail, meta={"kind": BUILTIN_DIRECTORIES})
        assert validate(b, BUILTIN_DIRECTORIES) == []

    def test_raw_path_accepted_for_boundary_wrap(self, jail: PathJail):
        b = Bundle(data=real_path(jail), meta={"kind": BUILTIN_DIRECTORIES})
        assert validate(b, BUILTIN_DIRECTORIES) == []

    def test_missing_data_rejected(self):
        b = Bundle(data=None, meta={"kind": BUILTIN_DIRECTORIES})
        assert validate(b, BUILTIN_DIRECTORIES)
