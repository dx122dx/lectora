# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""前端 ES Module 区（static/app）的模块图护栏。

不依赖 node：直接解析源码里的 import 说明符，核对
- 只用逻辑说明符 ``app/...``（由服务端 import map 版本化），不写相对路径；
- 被引用的模块文件真实存在；
- 分层单向：kernel 不引 domain/pages，domain 不引 pages；
- 模块图无循环依赖。
"""
from __future__ import annotations

import re
from pathlib import Path

from lectora.webview import static_assets as SA
from lectora.webview.static_assets import _STATIC_DIR

_APP = _STATIC_DIR / "app"

_IMPORT_RE = re.compile(
    r"""^\s*import\s+(?:[^'"\n]*?\s+from\s+)?['"]([^'"]+)['"]""",
    re.M,
)


def _modules() -> dict[str, Path]:
    if not _APP.is_dir():
        return {}
    return {
        p.relative_to(_STATIC_DIR).as_posix(): p
        for p in sorted(_APP.rglob("*.js"))
    }


def _imports(path: Path) -> list[str]:
    return _IMPORT_RE.findall(path.read_text(encoding="utf-8"))


def _layer(rel: str) -> str:
    parts = rel.split("/")
    if len(parts) < 3:
        return "top"
    return parts[1]


def test_imports_use_logical_specifiers_and_exist():
    mods = _modules()
    assert mods, "static/app 下没有模块文件"
    for rel, path in mods.items():
        for spec in _imports(path):
            assert spec.startswith("app/"), \
                f"{rel} 用了非逻辑说明符 import：{spec}"
            assert spec in mods, f"{rel} 引用了不存在的模块：{spec}"


def test_layering_is_one_way():
    for rel, path in _modules().items():
        src = _layer(rel)
        for spec in _imports(path):
            dst = _layer(spec)
            if src == "kernel":
                assert dst == "kernel", f"kernel 模块 {rel} 不允许 import {spec}"
            elif src == "domain":
                assert dst in ("kernel", "domain"), \
                    f"domain 模块 {rel} 不允许 import {spec}"
            elif src == "pages":
                assert dst in ("kernel", "domain"), \
                    f"page 模块 {rel} 不允许 import {spec}"


def test_module_graph_has_no_cycles():
    mods = _modules()
    graph = {rel: _imports(path) for rel, path in mods.items()}
    visiting: set[str] = set()
    done: set[str] = set()

    def walk(node: str, trail: list[str]) -> None:
        if node in done:
            return
        assert node not in visiting, "模块循环依赖：" + " → ".join(trail + [node])
        visiting.add(node)
        for dep in graph.get(node, ()):
            if dep in graph:
                walk(dep, trail + [node])
        visiting.discard(node)
        done.add(node)

    for rel in sorted(graph):
        walk(rel, [])


def test_entry_reaches_all_modules():
    mods = _modules()
    assert "app/main.js" in mods, "缺少入口模块 app/main.js"
    seen: set[str] = set()
    stack = ["app/main.js"]
    while stack:
        cur = stack.pop()
        if cur in seen or cur not in mods:
            continue
        seen.add(cur)
        stack.extend(_imports(mods[cur]))
    assert seen == set(mods), f"未被入口可达的模块：{sorted(set(mods) - seen)}"


def test_index_entry_and_importmap_placeholder():
    html = (_STATIC_DIR / "index.html").read_text(encoding="utf-8")
    assert '<script type="importmap">__LECTORA_IMPORT_MAP__</script>' in html
    assert '<script type="module" src="/static/app/main.js"></script>' in html
    assert not re.search(r'<script\s+src="/static/[^"]+"></script>', html), \
        "index.html 仍有 classic 脚本标签"


def test_import_map_covers_every_module():
    mapping = SA._module_import_map()
    mods = _modules()
    assert set(mapping) == set(mods)
    for rel, path in mods.items():
        v = path.stat().st_mtime_ns
        assert mapping[rel] == f"/static/{rel}?v={v}"


def test_inline_theme_key_matches_appearance_module():
    html = (_STATIC_DIR / "index.html").read_text(encoding="utf-8")
    src = (_APP / "domain" / "appearance.js").read_text(encoding="utf-8")
    assert html.count("lgqm.appearance") >= 1
    assert "APPEARANCE_KEY='lgqm.appearance'" in src
    for prop in ("data-theme", "--reader-fs", "--reader-lh"):
        assert prop in html and prop in src
    for field in ("theme", "fs", "lh"):
        assert f'a.{field}' in html and f'APPEAR.{field}' in src
