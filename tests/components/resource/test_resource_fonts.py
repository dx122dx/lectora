# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""本机字体清单（``resource.fonts``）：目录表 / 扫描 / 族名 / 反查文件。

不依赖本机真有字体：目录指到 tmp，用「垃圾字节 .ttf」验证降级路径
（解析失败回退文件名 stem）；排序与去重喂构造好的 face。
"""
from __future__ import annotations

from pathlib import Path

import pytest

from lectora.components.resource import fonts


@pytest.fixture
def fake_dir(tmp_path, monkeypatch):
    """字体目录 → tmp；同时清掉进程内缓存（跨用例不串味）。"""
    d = tmp_path / "fonts"
    d.mkdir()
    monkeypatch.setattr(fonts, "_cache", {})
    monkeypatch.setattr(fonts, "font_dirs", lambda: [d])
    return d


def _face(family: str, path: str = "f", index: int = 0,
          cjk: bool = False) -> fonts.FontFace:
    return fonts.FontFace(family=family, path=path, index=index, cjk=cjk)


# --------------------------------------------------------------------------- #
# 目录表
# --------------------------------------------------------------------------- #

class TestFontDirs:
    def test_windows_dirs(self, tmp_path, monkeypatch):
        win = tmp_path / "win"
        (win / "Fonts").mkdir(parents=True)
        local = tmp_path / "local"
        (local / "Microsoft" / "Windows" / "Fonts").mkdir(parents=True)
        monkeypatch.setattr(fonts.sys, "platform", "win32")
        monkeypatch.setenv("WINDIR", str(win))
        monkeypatch.setenv("LOCALAPPDATA", str(local))
        assert fonts.font_dirs() == [
            win / "Fonts",
            local / "Microsoft" / "Windows" / "Fonts"]

    def test_windows_without_localappdata(self, tmp_path, monkeypatch):
        win = tmp_path / "win"
        (win / "Fonts").mkdir(parents=True)
        monkeypatch.setattr(fonts.sys, "platform", "win32")
        monkeypatch.setenv("WINDIR", str(win))
        monkeypatch.delenv("LOCALAPPDATA", raising=False)
        assert fonts.font_dirs() == [win / "Fonts"]

    def test_linux_only_existing(self, tmp_path, monkeypatch):
        monkeypatch.setattr(fonts.sys, "platform", "linux")
        monkeypatch.setattr(fonts.Path, "home", lambda: tmp_path)
        assert fonts.font_dirs() == []          # tmp 下没有候选目录

    def test_missing_dir_dropped(self, tmp_path, monkeypatch):
        monkeypatch.setattr(fonts.sys, "platform", "win32")
        monkeypatch.setenv("WINDIR", str(tmp_path / "不存在"))
        monkeypatch.delenv("LOCALAPPDATA", raising=False)
        assert fonts.font_dirs() == []


# --------------------------------------------------------------------------- #
# 单文件 → face
# --------------------------------------------------------------------------- #

class TestFacesIn:
    def test_parse_failure_falls_back_to_stem(self, fake_dir: Path):
        p = fake_dir / "Fake Font.ttf"
        p.write_bytes(b"not a font")
        assert fonts._faces_in(p) == [_face("Fake Font", str(p))]

    def test_scans_only_font_suffixes(self, fake_dir: Path):
        (fake_dir / "readme.txt").write_text("x", encoding="utf-8")
        (fake_dir / "A.ttf").write_bytes(b"junk")
        assert [f["family"] for f in fonts.local_fonts()] == ["A"]

    def test_unreadable_dir_skipped(self, fake_dir, monkeypatch):
        """目录不可读只记 WARNING，不让整张清单失败。"""

        def boom(self, pattern):
            raise OSError("权限不足")

        monkeypatch.setattr(fonts.Path, "rglob", boom)
        assert fonts.local_fonts() == []


# --------------------------------------------------------------------------- #
# 清单：排序 / 去重 / 缓存
# --------------------------------------------------------------------------- #

class TestLocalFonts:
    def test_cjk_first_then_family(self, fake_dir: Path, monkeypatch):
        """顺序 = 下拉顺序：有中文能力 → 中文族名 → 族名序（外文垫底）。"""
        (fake_dir / "a.ttf").write_bytes(b"x")
        monkeypatch.setattr(fonts, "_faces_in", lambda p: [
            _face("Zed", str(p)),
            _face("Malgun Gothic", str(p), index=1, cjk=True),
            _face("汉字字体", str(p), index=2, cjk=True),
        ])
        assert [f["family"] for f in fonts.local_fonts()] == [
            "汉字字体", "Malgun Gothic", "Zed"]

    def test_cache_reuses_scan(self, fake_dir: Path, monkeypatch):
        (fake_dir / "A.ttf").write_bytes(b"junk")
        calls: list[Path] = []
        real = fonts._faces_in
        monkeypatch.setattr(fonts, "_faces_in",
                            lambda p: calls.append(p) or real(p))
        fonts.local_fonts()
        fonts.local_fonts()
        assert len(calls) == 1

    def test_refresh_rescans(self, fake_dir: Path, monkeypatch):
        (fake_dir / "A.ttf").write_bytes(b"junk")
        calls: list[Path] = []
        monkeypatch.setattr(fonts, "_faces_in", lambda p: calls.append(p) or [])
        fonts.local_fonts()
        fonts.local_fonts(refresh=True)
        assert len(calls) == 2

    def test_names_dedup_keeps_order(self, monkeypatch):
        monkeypatch.setattr(fonts, "local_fonts", lambda **kw: [
            _face("Latin"), _face("宋体", index=0, cjk=True),
            _face("宋体", index=1, cjk=True)])
        assert fonts.font_names() == ["Latin", "宋体"]


class TestFindFontFile:
    @staticmethod
    def _patch(monkeypatch, faces):
        monkeypatch.setattr(fonts, "local_fonts", lambda **kw: list(faces))

    def test_exact(self, monkeypatch):
        self._patch(monkeypatch, [_face("SimSun", "C:/f/simsun.ttc", cjk=True)])
        assert fonts.find_font_file("SimSun") == ("SimSun", "C:/f/simsun.ttc")

    def test_case_insensitive(self, monkeypatch):
        self._patch(monkeypatch, [_face("SimSun", "C:/f/simsun.ttc", cjk=True)])
        assert fonts.find_font_file("simsun") == ("SimSun", "C:/f/simsun.ttc")

    def test_missing_or_empty(self, monkeypatch):
        self._patch(monkeypatch, [])
        assert fonts.find_font_file("Nope") is None
        assert fonts.find_font_file("") is None
        assert fonts.find_font_file("   ") is None


class TestRealMachine:
    def test_scan_yields_families(self):
        """本机有已知字体目录时：清单非空且族名非空（否则跳过）。"""
        if not fonts.font_dirs():
            pytest.skip("本机没有已知字体目录")
        faces = fonts.local_fonts()
        assert faces
        assert all(f["family"] for f in faces)
