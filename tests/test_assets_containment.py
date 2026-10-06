# -*- coding: utf-8 -*-
"""路径包含性回归（Issue 1 / Issue 3）。

- Issue 1：assets 五 category 的 ``..`` 越界——读与写（open:// mode=w）
  都必须被拒，且不能逃出 assets_dir。
- Issue 3：``str.startswith`` 的前缀漏洞——``content-backup`` /
  ``assets-backup`` 这类同名前缀兄弟目录不得被判为「在根内」。
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.core.types import Chapter
from src.resource.origins import AssetRef, _parse_assets_path, is_contained
from src.resource.runners import register_builtin_runners
from src.resource.uri import UriRegistry

_SECRET_TEXT = "不应该被读到的内容"


@pytest.fixture
def token(root_token):
    """覆盖读写的宽 token（本文件测越界，不测鉴权；由 ROOT 派生）。"""
    from src.security import get_default_security
    return str(get_default_security().derive(root_token, [
        "get://assets/**", "read://assets/**", "open://assets/**",
        "url-bases://assets/**", "get://content/**", "get://config/**",
    ], note="test-containment"))


@pytest.fixture
def env(tmp_path, token, app_env):
    assets = tmp_path / "assets"
    content = tmp_path / "content"
    (assets / "local" / "sources" / "ns" / "src").mkdir(parents=True)
    assets.mkdir(exist_ok=True)
    content.mkdir(exist_ok=True)
    # 根之外的秘密：拼借用 tmp_path 根目录
    secret = tmp_path / "secret.txt"
    secret.write_text(_SECRET_TEXT, encoding="utf-8")
    reg = UriRegistry()
    register_builtin_runners(reg)
    # 环境（assets 根）由 core 层的 AppContext 提供；身份显式传参
    app_env(assets=assets, content=content, exports=content)
    return SimpleNamespace(assets=assets, content=content, reg=reg,
                           token=token)


class TestIsContained:
    def test_inside_true(self, tmp_path):
        root = tmp_path / "root"
        root.mkdir()
        assert is_contained(root / "a" / "b.txt", root)

    def test_root_itself_true(self, tmp_path):
        root = tmp_path / "root"
        root.mkdir()
        assert is_contained(root, root)

    def test_sibling_prefix_false(self, tmp_path):
        """Issue 3：同名前缀的兄弟目录不得算作在根内。"""
        root = tmp_path / "root"
        sibling = tmp_path / "root-backup"
        root.mkdir()
        sibling.mkdir()
        # 字符串前缀比较会误判通过；包含语义必须拒绝
        assert str(sibling).startswith(str(root))
        assert not is_contained(sibling / "x.md", root)

    def test_parent_false(self, tmp_path):
        root = tmp_path / "root"
        root.mkdir()
        assert not is_contained(tmp_path / "x.md", root)


class TestAssetRefLocate:
    @pytest.mark.parametrize("path", [
        "sources/ns:src/../../../../secret.txt",   # raw 之外的标准 category
        "plugins/shudugu.org/../../secret.txt",
        "modules/ns:mod/../../secret.txt",
        "cache/../../../secret.txt",
        "local/../../../secret.txt",
        "shared/foo/../../../secret.txt",
        "../../secret.txt",                        # raw fallback
    ])
    def test_dotdot_rejected(self, env, path):
        with pytest.raises(Exception) as ei:
            _parse_assets_path(path)
        assert "不允许" in str(ei.value)

    def test_locate_stays_inside(self, env):
        """正常路径不受影响：返回值仍是拼接结果。"""
        ref = AssetRef(category="sources",
                       key=_parse_assets_path(
                           "sources/ns:src/constants.json").key,
                       rel="constants.json")
        got = ref.locate(env.assets)
        assert got == (env.assets / "local" / "sources" / "ns"
                       / "src" / "constants.json")

    def test_locate_plugins_and_modules(self, env):
        """新类别映射：plugins/<ns> 与 modules/<ns>:<name> 各拆两级目录。"""
        plugins = _parse_assets_path("plugins/shudugu.org/urls.json")
        assert plugins.locate(env.assets) == (
            env.assets / "local" / "plugins" / "shudugu.org" / "urls.json")
        mods = _parse_assets_path("modules/shudugu.org:get-txt/meta.json")
        assert mods.locate(env.assets) == (
            env.assets / "local" / "modules" / "shudugu.org"
            / "get-txt" / "meta.json")

    def test_locate_escape_rejected(self, env):
        """绕过 _parse_assets_path 直接构造出越界 ref 也必须被拒。"""
        ref = AssetRef(category="cache", key=None,
                       rel="../../../secret.txt")
        with pytest.raises(Exception) as ei:
            ref.locate(env.assets)
        assert "越界" in str(ei.value)

    def test_locate_absolute_rel_rejected(self, env):
        """绝对路径 rel：Windows/Linux 都不允许逃出根目录。"""
        ref = AssetRef(category="raw", key=None,
                       rel=str(env.assets.parent / "secret.txt"))
        with pytest.raises(Exception) as ei:
            ref.locate(env.assets)
        assert "越界" in str(ei.value)


class TestResolveContainment:
    def test_read_via_uri_rejected(self, env):
        """Issue 1 读侧：read://assets/raw/../../../secret.txt 必须拿不到内容。"""
        r = env.reg.resolve(
            "read://assets/raw/../../../secret.txt", token=env.token)
        assert not r.ok
        assert r.data["code"] == "malformed"
        assert _SECRET_TEXT not in str(r.data.get("message", ""))

    def test_get_value_rejected(self, env):
        r = env.reg.resolve(
            "get://assets/local/../../../secret.txt", token=env.token)
        assert not r.ok

    def test_open_write_rejected(self, env):
        """Issue 1 写侧：不得在根目录之外创建文件。"""
        outside = env.assets.parent / "pwned.txt"
        r = env.reg.resolve(
            "open://assets/local/../../../pwned.txt?mode=w", token=env.token)
        assert not r.ok, "越界写竟被放行"
        assert not outside.exists()

    def test_symlink_escape_rejected(self, env):
        """符号链接指向根目录之外——locate 的包含检查基于 resolve()。"""
        link = env.assets / "escape"
        target = env.assets.parent / "secret.txt"
        try:
            link.symlink_to(target)
        except (OSError, NotImplementedError):
            pytest.skip("当前环境无法创建符号链接")
        ref = AssetRef(category="raw", key=None, rel="escape")
        with pytest.raises(Exception) as ei:
            ref.locate(env.assets)
        assert "越界" in str(ei.value)


class TestVfsContainment:
    def test_sibling_dir_not_reachable(self, tmp_path):
        """Issue 3：VFS 不得读到 ``<root>-backup`` 兄弟目录。"""
        from src.content.vfs import VFS
        root = tmp_path / "content"
        sibling = tmp_path / "content-backup"
        root.mkdir()
        sibling.mkdir()
        (sibling / "x.md").write_text(_SECRET_TEXT, encoding="utf-8")
        vfs = VFS(root)
        # rel 里出现 '..' 会被 _abs 直接拒绝
        assert vfs._abs("../content-backup/x") is None
        assert vfs.exist("../content-backup/x") is False


class TestPipelineDefContainment:
    def test_sibling_prefix_rejected(self, tmp_path):
        """Issue 3：pipeline 定义不得取自 data_dir 的兄弟目录。"""
        from src.pipeline.steps import load_pipeline_def
        data_root = tmp_path / "data"
        sibling = tmp_path / "data-backup"
        data_root.mkdir()
        sibling.mkdir()
        (sibling / "p.json").write_text("[]", encoding="utf-8")
        ch = Chapter(rel="", meta={"pipeline": "../data-backup/p.json"})
        # rel 含 '..' 在更早的前置校验里就被拒
        with pytest.raises(ValueError):
            load_pipeline_def(ch, data_root)

    def test_relative_inner_ok(self, tmp_path):
        from src.pipeline.steps import load_pipeline_def
        data_root = tmp_path / "data"
        data_root.mkdir()
        (data_root / "p.json").write_text(
            json.dumps(["get-web"]), encoding="utf-8")
        ch = Chapter(rel="", meta={"pipeline": "p.json"})
        assert load_pipeline_def(ch, data_root) == [{"module": "get-web",
                                                     "params": {}}]


# =========================================================================== #
# Issue 6 / 7：下载等待挂起 与 任务表治理
# =========================================================================== #

class TestWaitNoHang:
    """Issue 6：wait() 必须把「失败项」与「非 http」也算作完成。"""

    def test_failed_url_returns_immediately(self, env):
        store = _make_store(env)
        url = "http://x/never.png"
        store._dl_failed.add(url)
        t0 = time.monotonic()
        store.wait([url], timeout=30.0)
        assert time.monotonic() - t0 < 1.0

    def test_non_http_url_returns_immediately(self, env):
        """非 http URL 永不入队 —— 旧实现会把它挂到超时。"""
        store = _make_store(env)
        t0 = time.monotonic()
        store.wait(["get://assets/cache/x.png"], timeout=30.0)
        assert time.monotonic() - t0 < 1.0

    def test_cache_http_does_not_wait_when_nothing_queued(self, env):
        """submit 返回 0 时 _cache_http 不应阻塞。"""
        store = _make_store(env)
        seen: list[bool] = []

        original_wait = store.wait

        def spy_wait(urls, timeout=None):
            seen.append(True)
            return original_wait(urls, timeout)

        store.wait = spy_wait  # type: ignore[method-assign]
        url = "http://x/never.png"
        store._dl_failed.add(url)
        assert store._cache_http(url, allow_download=True) is None
        assert seen == [], "入队 0 个却仍调用了 wait"


def _make_store(env):
    """构造一个不启动 worker 的 AssetStore（只测 wait/_cache_http）。"""
    from src.resource.asset import AssetStore
    store = AssetStore(env.assets, http=_FakeNoopHttp(),
                       registry=env.reg)
    store._dl_workers_n = 0
    return store


class _FakeNoopHttp:
    def get_bytes(self, url, *a, **kw):
        raise RuntimeError("no network in tests")


class TestTaskTableGovernance:
    """Issue 7：容量上限 + 完成态回收 + 快照在锁内。"""

    def test_gc_drops_finished_past_ttl(self):
        import src.resource.origins as O
        try:
            O.TASKS["t1"] = {"state": "done"}
            O._TASKS_FINISHED["t1"] = time.monotonic() - O._TASKS_TTL - 1
            with O._TASKS_LOCK:
                O._gc_tasks()
            assert "t1" not in O.TASKS
            assert "t1" not in O._TASKS_FINISHED
        finally:
            O.TASKS.pop("t1", None)
            O._TASKS_FINISHED.pop("t1", None)

    def test_running_task_survives_gc(self):
        import src.resource.origins as O
        try:
            O.TASKS["run"] = {"state": "running"}
            with O._TASKS_LOCK:
                O._gc_tasks()
            assert "run" in O.TASKS, "运行中的任务不应被回收"
        finally:
            O.TASKS.pop("run", None)

    def test_capacity_full_rejects_new_task(self, env):
        import src.resource.origins as O
        saved = dict(O.TASKS)
        try:
            O.TASKS.clear()
            O._TASKS_FINISHED.clear()
            for i in range(O._TASKS_MAX):
                O.TASKS[f"run{i}"] = {"state": "running"}
            with pytest.raises(Exception) as ei:
                O._task_new(["export", "EPUB"], {"targets": ["a/b"]})
            assert "任务过多" in str(ei.value)
        finally:
            O.TASKS.clear()
            O.TASKS.update(saved)
            O._TASKS_FINISHED.clear()

    def test_recycle_oldest_finished_when_over_cap(self):
        import src.resource.origins as O
        try:
            O.TASKS.clear()
            O._TASKS_FINISHED.clear()
            now = time.monotonic()
            for i in range(O._TASKS_MAX):
                tid = f"f{i}"
                O.TASKS[tid] = {"state": "done"}
                O._TASKS_FINISHED[tid] = now - (O._TASKS_MAX - i)
            O.TASKS["new-running"] = {"state": "running"}
            with O._TASKS_LOCK:
                O._gc_tasks()
            assert len(O.TASKS) <= O._TASKS_MAX
            assert "new-running" in O.TASKS
            assert "f0" not in O.TASKS          # 最旧的已被回收
        finally:
            O.TASKS.clear()
            O._TASKS_FINISHED.clear()


# =========================================================================== #
# cache fastpath：包含性 + 鉴权
# =========================================================================== #

class TestCacheFastpath:
    """``AssetStore.local`` 的 cache fastpath 必须先鉴权、再做包含性检查。"""

    @pytest.fixture
    def tok(self, root_token):
        from src.security import get_default_security
        return get_default_security().derive(
            root_token, ["get://assets/**"], note="fastpath")

    def _put_cache(self, env, name: str = "hit.png") -> None:
        p = env.assets / "cache" / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"png-bytes")

    def test_normal_hit_returns_asset(self, env, tok):
        store = _make_store(env)
        self._put_cache(env)
        asset = store.local("get://assets/cache/hit.png", tok)
        assert asset is not None
        assert asset.read_bytes() == b"png-bytes"

    def test_requires_token(self, env, tok):
        """无 token → 不再放行（旧实现绕过 SecurityManager.check）。"""
        store = _make_store(env)
        self._put_cache(env)
        assert store.local("get://assets/cache/hit.png", None) is None

    def test_insufficient_permission(self, env, root_token):
        from src.security import get_default_security
        other = get_default_security().derive(
            root_token, ["get://content/**"], note="no-assets")
        store = _make_store(env)
        self._put_cache(env)
        assert store.local("get://assets/cache/hit.png", other) is None

    @pytest.mark.parametrize("rel", [
        r"..\..\secret.png",        # Windows 反斜杠也是分隔符
        "../../secret.png",
        "/secret.png",              # 绝对路径
        "C:/secret.png",            # 盘符
    ])
    def test_escape_rejected(self, env, tok, rel):
        store = _make_store(env)
        assert store.local(f"get://assets/cache/{rel}", tok,
                           allow_download=False) is None
        assert (env.assets.parent / "secret.txt").read_text(
            encoding="utf-8") == _SECRET_TEXT      # 秘密没被读走
