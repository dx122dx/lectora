# -*- coding: utf-8 -*-
"""VFS：卷 / 章节物理路径、归一化、mtime。"""
from __future__ import annotations

import time
from pathlib import Path

import pytest

from src.content.vfs import VFS

# --------------------------------------------------------------------------- #
# 写盘物理路径
# --------------------------------------------------------------------------- #

def test_update_root_volume_writes_index(tmp_content: Path):
    vfs = VFS(tmp_content)
    vfs.update("", {"type": "volume", "title": "根", "body": ""}, force=True)
    assert (tmp_content / "_index.md").is_file()


def test_update_chapter_writes_md(tmp_content: Path):
    vfs = VFS(tmp_content)
    vfs.update("A/1", "正文", force=True)
    assert (tmp_content / "A" / "1.md").is_file()


def test_update_volume_writes_index(tmp_content: Path):
    vfs = VFS(tmp_content)
    vfs.update("A", {"type": "volume", "title": "卷A", "body": ""},
               force=True)
    assert (tmp_content / "A" / "_index.md").is_file()


def test_norm_strips_md_suffix(tmp_content: Path):
    vfs = VFS(tmp_content)
    vfs.update("A/1.md", "x", force=True)
    assert (tmp_content / "A" / "1.md").is_file()
    assert vfs.exist("A/1")
    assert vfs.exist("A/1.md")


# --------------------------------------------------------------------------- #
# 读取
# --------------------------------------------------------------------------- #

def test_read_chapter_roundtrip(tmp_content: Path):
    vfs = VFS(tmp_content)
    vfs.update("A/1", "---\ntitle: 一\n---\n\nhello", force=True)
    ch = vfs.read("A/1")
    assert ch is not None
    assert not ch.is_volume
    assert ch.title == "一"
    assert "hello" in ch.body


def test_read_volume(tmp_content: Path):
    vfs = VFS(tmp_content)
    vfs.update("A", {"type": "volume", "title": "卷A", "body": "序"},
               force=True)
    ch = vfs.read("A")
    assert ch is not None
    assert ch.is_volume
    assert ch.title == "卷A"


def test_read_missing_returns_none(tmp_content: Path):
    vfs = VFS(tmp_content)
    assert vfs.read("nope") is None


def test_read_load_false(tmp_content: Path):
    """load=False 时不应触发 runner（虽然本测试无 runner，仅保证不崩）。"""
    vfs = VFS(tmp_content)
    vfs.update("A/1", "x", force=True)
    ch = vfs.read("A/1", load=False)
    assert ch is not None


# --------------------------------------------------------------------------- #
# 冲突 / 删除
# --------------------------------------------------------------------------- #

def test_update_without_force_raises(tmp_content: Path):
    vfs = VFS(tmp_content)
    vfs.update("A/1", "x", force=True)
    with pytest.raises(FileExistsError):
        vfs.update("A/1", "y")


def test_delete_chapter(tmp_content: Path):
    vfs = VFS(tmp_content)
    vfs.update("A/1", "x", force=True)
    assert vfs.exist("A/1")
    assert vfs.delete("A/1") is True
    assert not vfs.exist("A/1")


def test_update_volume_removes_old_same_name_md(tmp_content: Path):
    """章节 → 卷迁移：写 _index.md 时应删同名 .md。"""
    vfs = VFS(tmp_content)
    vfs.update("A", "正文", force=True)             # 章节
    assert (tmp_content / "A.md").is_file()
    vfs.update("A", {"type": "volume", "title": "A"}, force=True)
    assert (tmp_content / "A" / "_index.md").is_file()
    assert not (tmp_content / "A.md").is_file()     # 已删


# --------------------------------------------------------------------------- #
# 列表 / 统计
# --------------------------------------------------------------------------- #

def test_list_natural_order(tmp_content: Path):
    vfs = VFS(tmp_content)
    for name in ["A/10", "A/2", "A/1"]:
        vfs.update(name, "x", force=True)
    nodes = vfs.list("A")
    assert [n.name for n in nodes] == ["1", "2", "10"]


def test_list_volume_first(tmp_content: Path):
    vfs = VFS(tmp_content)
    vfs.update("A/1", "x", force=True)
    vfs.update("A/B", {"type": "volume", "title": "B"}, force=True)
    nodes = vfs.list("A")
    assert nodes[0].kind == "volume"


def test_iter_scan_matches_list(tmp_content: Path):
    """iter_scan 的顺序与过滤与 list 完全一致（卷先 + 自然序）。"""
    vfs = VFS(tmp_content)
    for name in ["A/10", "A/1", "A/2"]:
        vfs.update(name, "x", force=True)
    vfs.update("A/B", {"type": "volume", "title": "B"}, force=True)
    expected = [n.rel for n in vfs.list("A")]
    assert expected == ["A/B", "A/1", "A/2", "A/10"]
    assert [n.rel for n in vfs.iter_scan("A")] == expected


def test_iter_scan_parses_one_at_a_time(tmp_content: Path, monkeypatch):
    """逐条产出：取第一条时只解析 1 个条目（流式的收益边界）。"""
    vfs = VFS(tmp_content)
    for name in ("1", "2", "3"):
        vfs.update(f"A/{name}", "x", force=True)
    calls = {"n": 0}
    orig = VFS._read_meta_path

    def counting(self, p):
        calls["n"] += 1
        return orig(self, p)

    monkeypatch.setattr(VFS, "_read_meta_path", counting)
    gen = vfs.iter_scan("A")
    first = next(gen)
    assert first.name == "1"
    assert calls["n"] == 1
    gen.close()


def test_iter_scan_cache_hit_no_reparse(tmp_content: Path, monkeypatch):
    """缓存命中时按缓存顺序产出，不再解析 front matter。"""
    vfs = VFS(tmp_content)
    vfs.update("A/1", "x", force=True)
    assert [n.name for n in vfs.iter_scan("A")] == ["1"]     # 首次：写缓存
    calls = {"n": 0}
    orig = VFS._read_meta_path

    def counting(self, p):
        calls["n"] += 1
        return orig(self, p)

    monkeypatch.setattr(VFS, "_read_meta_path", counting)
    assert [n.name for n in vfs.iter_scan("A")] == ["1"]
    assert calls["n"] == 0


def test_iter_scan_abort_writes_no_cache(tmp_content: Path):
    """消费方中途退出（客户端断开）→ 不写半份缓存。"""
    vfs = VFS(tmp_content)
    vfs.update("A/1", "x", force=True)
    vfs.update("A/2", "x", force=True)
    gen = vfs.iter_scan("A")
    assert next(gen).name == "1"
    gen.close()                                             # 模拟断开
    assert "A" not in vfs._list_cache


def test_iter_scan_error_midway_writes_no_cache(tmp_content: Path,
                                                monkeypatch):
    """迭代**中途抛异常**（不是消费方 close）→ 同样不留半份缓存。

    与 ``test_iter_scan_abort_writes_no_cache`` 是两条路径：那条走 GeneratorExit
    （消费方主动关），这条是生成器体内抛错 —— 缓存写入在 for 之后，两者都不该落。
    """
    vfs = VFS(tmp_content)
    vfs.update("A/1", "x", force=True)
    vfs.update("A/2", "x", force=True)
    calls = {"n": 0}
    orig = VFS._node_of

    def boom(self, p, name, is_volume, rel):
        calls["n"] += 1
        if calls["n"] >= 2:
            raise RuntimeError("front matter 损坏")
        return orig(self, p, name, is_volume, rel)

    monkeypatch.setattr(VFS, "_node_of", boom)
    gen = vfs.iter_scan("A")
    assert next(gen).name == "1"
    with pytest.raises(RuntimeError):
        next(gen)
    assert "A" not in vfs._list_cache


def test_count_children_matches_list(tmp_content: Path):
    """廉价计数与 list 的条目数一致（同一套过滤规则）。"""
    vfs = VFS(tmp_content)
    vfs.update("A/1", "x", force=True)
    vfs.update("A/B", {"type": "volume", "title": "B"}, force=True)
    (tmp_content / "A" / "_index.md").write_text("---\ntitle: A\n---\n",
                                                 encoding="utf-8")
    (tmp_content / "A" / ".hidden.md").write_text("x", encoding="utf-8")
    assert vfs.count_children("A") == len(vfs.list("A")) == 2
    assert vfs.count_children("no/such") == 0


def test_count(tmp_content: Path):
    vfs = VFS(tmp_content)
    vfs.update("A", {"type": "volume", "title": "A"}, force=True)
    vfs.update("A/1", "x", force=True)
    vfs.update("A/2", "x", force=True)
    vfs.update("B", {"type": "volume", "title": "B"}, force=True)
    n_vol, n_md = vfs.count("")
    assert n_vol == 2
    assert n_md == 2


def test_count_ignores_index(tmp_content: Path):
    vfs = VFS(tmp_content)
    vfs.update("", {"type": "volume", "title": "根"}, force=True)
    vfs.update("A", {"type": "volume", "title": "A"}, force=True)
    _, n_md = vfs.count("")
    assert n_md == 0


# --------------------------------------------------------------------------- #
# mtime
# --------------------------------------------------------------------------- #

def test_mtime_changes_after_update(tmp_content: Path):
    vfs = VFS(tmp_content)
    vfs.update("A/1", "x", force=True)
    m1 = vfs.mtime("A/1")
    assert m1 > 0
    time.sleep(0.02)
    vfs.update("A/1", "y", force=True)
    m2 = vfs.mtime("A/1")
    assert m2 != m1


def test_mtime_missing_returns_zero(tmp_content: Path):
    vfs = VFS(tmp_content)
    assert vfs.mtime("nope") == 0


# --------------------------------------------------------------------------- #
# 安全检查
# --------------------------------------------------------------------------- #

def test_path_traversal_blocked(tmp_content: Path):
    vfs = VFS(tmp_content)
    with pytest.raises(ValueError):
        vfs.update("../../evil", "x", force=True)


def test_empty_rel_rejects_chapter(tmp_content: Path):
    vfs = VFS(tmp_content)
    with pytest.raises(ValueError):
        vfs.update("", "x", force=True)


# --------------------------------------------------------------------------- #
# count 口径（隐藏条目）
# --------------------------------------------------------------------------- #

class TestCountHidden:
    """``count`` 与 ``list`` / ``count_children`` 同口径：`.` 前缀 = 不进不计。"""

    def test_hidden_entries_not_counted(self, tmp_content: Path):
        vfs = VFS(tmp_content)
        vfs.update("A/1", "x", force=True)
        hidden = tmp_content / ".cache"
        (hidden / "inner").mkdir(parents=True)
        (hidden / "stray.md").write_text("x", encoding="utf-8")
        (hidden / "inner" / "stray2.md").write_text("x", encoding="utf-8")
        (tmp_content / ".hidden.md").write_text("x", encoding="utf-8")

        assert vfs.count("") == (1, 1)             # 只有卷 A / 章 A/1
        assert len(vfs.list("", limit=0)) == 1     # 列表口径：只有 A

    def test_matches_list_recursively(self, tmp_content: Path):
        vfs = VFS(tmp_content)
        for rel in ("A/1", "A/2", "A/B/3", "C/4"):
            vfs.update(rel, "x", force=True)
        (tmp_content / ".trash").mkdir()
        (tmp_content / ".trash" / "x.md").write_text("x", encoding="utf-8")

        # 卷：A、A/B、C（不含 .trash）；章：A/1、A/2、A/B/3、C/4
        assert vfs.count("") == (3, 4)