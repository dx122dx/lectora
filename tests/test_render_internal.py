# -*- coding: utf-8 -*-
"""AssetStore：URI 解析 / 缓存 / 递归 / 占位符。"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.resource.asset import AssetStore
from src.resource.render import render_markdown
from src.resource.runners import register_builtin_runners
from src.resource.uri import UriRegistry

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


class _FakeHttp:
    def __init__(self) -> None:
        self.mapping: dict[str, bytes] = {}
        self.calls: list[str] = []

    def get_bytes(self, url: str, timeout: int = 30,
                  headers=None, impersonate="chrome") -> bytes:
        self.calls.append(url)
        if url not in self.mapping:
            raise RuntimeError(f"404: {url}")
        return self.mapping[url]


_CONSTANTS_REL = "local/sources/ns/src/constants.json"


def _write_constants(assets: Path, data: dict) -> None:
    p = assets / _CONSTANTS_REL
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


@pytest.fixture
def env(tmp_path, default_token, app_env):
    assets = tmp_path / "assets"
    assets.mkdir()
    _write_constants(assets, {
        "halu": {"image_bases": ["http://a/", "http://b/"]},
    })

    reg = UriRegistry()
    register_builtin_runners(reg)

    http = _FakeHttp()
    store = AssetStore(assets, http=http, registry=reg)
    app_env(assets=assets)

    return SimpleNamespace(assets=assets, registry=reg, http=http,
                           store=store, token=default_token)


URL_BASES = ("url-bases://assets/sources/ns:src"
             "/@halu.image_bases?path=x.png")
GET_INNER = "get://assets/sources/ns:src/inner.png"


class TestUrlBases:
    def test_first_404_second_hit(self, env):
        env.http.mapping["http://b/x.png"] = PNG
        got = env.store.local(URL_BASES, env.token)
        assert got is not None
        assert got.exists()
        assert env.http.calls == ["http://a/x.png", "http://b/x.png"]

    def test_first_hit(self, env):
        env.http.mapping["http://a/x.png"] = PNG
        got = env.store.local(URL_BASES, env.token)
        assert got is not None
        assert env.http.calls == ["http://a/x.png"]

    def test_all_404(self, env):
        assert env.store.local(URL_BASES, env.token) is None
        assert env.http.calls == ["http://a/x.png", "http://b/x.png"]

    def test_cache_hit_no_second_download(self, env):
        env.http.mapping["http://a/x.png"] = PNG
        env.store.local(URL_BASES, env.token)
        n_before = len(env.http.calls)
        env.store.local(URL_BASES, env.token)
        assert len(env.http.calls) == n_before


class TestOtherSchemes:
    def test_external_download(self, env):
        env.http.mapping["http://x/y.png"] = PNG
        got = env.store.local("http://x/y.png", env.token)
        assert got is not None
        assert got.exists()

    def test_external_404(self, env):
        assert env.store.local("http://x/no.png", env.token) is None

    def test_data_uri_returns_none(self, env):
        assert env.store.local(
            "data:image/png;base64,AAAA", env.token) is None

    def test_relative_path_returns_none(self, env):
        assert env.store.local("foo/bar.png", env.token) is None

    def test_empty_returns_none(self, env):
        assert env.store.local("", env.token) is None


class TestRecursion:
    def test_assets_get_returns_asset(self, env):
        inner = (env.assets / "local" / "sources" / "ns" / "src"
                 / "inner.png")
        inner.parent.mkdir(parents=True, exist_ok=True)
        inner.write_bytes(PNG)
        got = env.store.local(GET_INNER, env.token)
        assert got is not None
        assert got.exists()

    def test_depth_exceeded(self, env):
        _write_constants(env.assets, {
            "halu": {"image_bases": [
                "url-bases://assets/sources/ns:src"
                "/@halu.image_bases?path=x.png",
            ]},
        })
        assert env.store.local(URL_BASES, env.token) is None


class TestRenderMarkdown:
    def test_placeholder_when_missing(self, env):
        out = render_markdown(f"![alt]({URL_BASES})", env.store, env.token)
        assert "img-missing" in out
        assert "图片加载失败" in out

    def test_hit_rewrites_to_file_url(self, env):
        env.http.mapping["http://a/x.png"] = PNG
        out = render_markdown(f"![alt]({URL_BASES})", env.store, env.token)
        assert "file://" in out
        assert "img-missing" not in out

    def test_external_cached(self, env):
        env.http.mapping["https://x/y.png"] = PNG
        out = render_markdown("![alt](https://x/y.png)",
                              env.store, env.token)
        assert "file://" in out

    def test_data_uri_untouched(self, env):
        out = render_markdown("![alt](data:image/png;base64,AAAA)",
                              env.store, env.token)
        assert 'src="data:image/png;base64,AAAA"' in out

    def test_allow_download_false_placeholder(self, env):
        env.http.mapping["http://a/x.png"] = PNG
        out = render_markdown(f"![alt]({URL_BASES})", env.store, env.token,
                              allow_download=False)
        assert "img-missing" in out
        assert env.http.calls == []

    def test_stream_wraps_internal(self, env):
        out = render_markdown(f"![alt]({URL_BASES})", env.store, env.token,
                              stream=True)
        assert "/api/internal?uri=" in out
        assert env.http.calls == []

    def test_stream_http_untouched(self, env):
        out = render_markdown("![alt](https://x/y.png)", env.store, env.token,
                              stream=True)
        assert 'src="https://x/y.png"' in out

    def test_stream_data_untouched(self, env):
        out = render_markdown("![alt](data:image/png;base64,AAAA)",
                              env.store, env.token, stream=True)
        assert 'src="data:image/png;base64,AAAA"' in out


class TestHelpers:
    def test_is_cached_hit(self, env):
        env.http.mapping["http://a/x.png"] = PNG
        env.store.local(URL_BASES, env.token)
        got = env.store.is_cached(URL_BASES, env.token)
        assert got is not None and got.exists()

    def test_is_cached_miss_no_download(self, env):
        env.http.mapping["http://a/x.png"] = PNG
        assert env.store.is_cached(URL_BASES, env.token) is None
        assert env.http.calls == []

    def test_expand_two_bases(self, env):
        urls = env.store.expand(URL_BASES, env.token)
        assert urls == ["http://a/x.png", "http://b/x.png"]

    def test_expand_data_empty(self, env):
        assert env.store.expand(
            "data:image/png;base64,AAAA", env.token) == []