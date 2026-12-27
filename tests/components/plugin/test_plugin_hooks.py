# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""插件 hooks.init：注册自有 Kind、失败整插件回滚、归属限制与发现期不执行。"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from lectora.components.contribution.component import ContributionsComponent
from lectora.components.paths.component import PathsComponent
from lectora.components.plugin.component import (PluginRegistryComponent,
                                                 PluginViewComponent)
from lectora.utils.identifier import Identifier


def _write_plugin(session, pid: str, provides: dict,
                  files: dict[str, str], *, hooks: dict | None = None) -> None:
    folder = session.get[PathsComponent]().plugin_code_dir / pid
    folder.mkdir(parents=True, exist_ok=True)
    for rel, text in files.items():
        target = folder / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    manifest = {
        "id": pid, "version": "1.0.0", "api_version": 2,
        "provides": provides,
    }
    if hooks is not None:
        manifest["hooks"] = hooks
    (folder / "plugin.json").write_text(
        json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    view = session.get[PluginViewComponent]()
    info = next(i for i in view.infos() if i.id == pid)
    view.mark_trusted(info)


_KIND_CODE = '''\
from lectora.components.contribution import (
    Contribution, ContributionKind, parse_ref_declarations, source_plugin)
from lectora.components.contribution.component import ContributionsComponent
from lectora.core.session import Session
from lectora.utils.identifier import Identifier

def _expand(decl, source, ns):
    value = source.import_ref(decl.ref, decl.id, "条目")
    return [Contribution(
        kind=KIND.id, ident=Identifier(ns, decl.id), data=value,
        source=source_plugin(ns))]


KIND = ContributionKind(
    id=Identifier("__PID__", "item"),
    singular="条目",
    provider="ref",
    parse=parse_ref_declarations,
    expand=_expand,
)


def initialize():
    Session.current().get[ContributionsComponent]().register_kind(KIND)
'''

_IMPL_CODE = '''\
ITEM = 42
'''


def test_init_registers_kind_before_own_declarations(session):
    pid = "z.kind"
    _write_plugin(
        session, pid, {"z.kind:item": {"thing": "impl:ITEM"}},
        {"hooks.py": _KIND_CODE.replace("__PID__", pid),
         "impl.py": _IMPL_CODE},
        hooks={"init": "hooks:initialize"})
    registry = session.get[PluginRegistryComponent]()
    assert registry.status[pid] == "ok"
    contributions = session.get[ContributionsComponent]()
    assert contributions.has_kind("item")
    got = contributions.resolve("z.kind:item", "z.kind:thing")
    assert got.data == 42


def test_init_failure_rolls_back_kind_and_records(session):
    pid = "z.bad"
    code = _KIND_CODE.replace("__PID__", pid) + '''

def initialize():
    c = Session.current().get[ContributionsComponent]()
    c.register_kind(KIND)
    c.contribute(KIND.id, Identifier("z.bad", "x"), 1)
    raise RuntimeError("init 炸了")
'''
    _write_plugin(session, pid, {}, {"hooks.py": code},
                  hooks={"init": "hooks:initialize"})
    registry = session.get[PluginRegistryComponent]()
    assert registry.status[pid].startswith("error")
    assert "init 炸了" in registry.status[pid]
    assert pid not in registry.manifests
    contributions = session.get[ContributionsComponent]()
    assert not contributions.has_kind("z.bad:item")
    assert not contributions.has("z.bad:item", "z.bad:x")


def test_init_cannot_register_foreign_namespace(session):
    pid = "z.foreign"
    code = _KIND_CODE.replace("__PID__", "other.plugin")
    _write_plugin(session, pid, {}, {"hooks.py": code},
                  hooks={"init": "hooks:initialize"})
    registry = session.get[PluginRegistryComponent]()
    assert registry.status[pid].startswith("error")
    assert "归属" in registry.status[pid]
    assert pid not in registry.manifests
    contributions = session.get[ContributionsComponent]()
    assert not contributions.has_kind("other.plugin:item")


def test_discovery_does_not_execute_init(session, tmp_path: Path):
    pid = "z.lazy"
    marker = tmp_path / "marker.txt"
    code = (
        "from pathlib import Path\n"
        f"Path({str(marker)!r}).write_text('ran', encoding='utf-8')\n"
        "def initialize():\n"
        "    pass\n"
    )
    _write_plugin(session, pid, {}, {"hooks.py": code},
                  hooks={"init": "hooks:initialize"})
    view = session.get[PluginViewComponent]()
    assert any(i.id == pid for i in view.infos())
    assert not marker.exists()
    session.get[PluginRegistryComponent]()
    assert marker.read_text(encoding="utf-8") == "ran"
