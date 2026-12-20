# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""AssetStore 收尾：常驻下载线程必须能被停掉（幂等）。"""
from __future__ import annotations

import threading
from pathlib import Path

from tests.support import make_registry
from lectora.components.resource.asset import AssetStore

_PREFIX = "lgqm-img-dl-"


def _alive() -> list[str]:
    return [t.name for t in threading.enumerate()
            if t.name.startswith(_PREFIX) and t.is_alive()]


def test_close_stops_workers(tmp_path: Path):
    store = AssetStore(tmp_path / "assets", make_registry(), workers=2)
    store._ensure_workers()
    assert len(_alive()) == 2

    store.close()
    assert _alive() == []


def test_close_is_idempotent_and_prestart_safe(tmp_path: Path):
    store = AssetStore(tmp_path / "assets", make_registry(), workers=1)

    store.close()          # 从未启动过 worker
    store._ensure_workers()
    store.close()
    store.close()
    assert _alive() == []
