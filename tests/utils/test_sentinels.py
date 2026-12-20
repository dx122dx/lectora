# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""全局哨兵：唯一性、共享性、pickle 与重载行为。

哨兵的 bug 都是"身份"上的 bug：两处各造一个 ``Sentinel("UNSET")``，
``is`` 比较就静默失效。这里把"同一性"钉成回归测试。
"""
from __future__ import annotations

import pickle
import subprocess
import sys

from typing_extensions import Sentinel

import lectora.utils.config.fields as fields
import lectora.utils.dotkeys as dotkeys
import lectora.components.module.context as context
from lectora.utils.sentinels import MISSING, UNSET


class TestUniqueness:
    def test_everywhere_is_the_same_object(self):
        """各模块用的是同一枚哨兵。"""
        assert context.UNSET is UNSET
        assert fields.MISSING is MISSING
        assert dotkeys.MISSING is MISSING

    def test_constructing_again_is_a_different_object(self):
        """``Sentinel`` 不按名字驻留：重造的不是同一个对象。"""
        assert Sentinel("UNSET") is not UNSET
        assert Sentinel("MISSING") is not MISSING

    def test_truthy(self):
        """哨兵是真值：不能靠假值判断。"""
        assert bool(UNSET) is True
        assert bool(MISSING) is True

    def test_same_class(self):
        """两枚同属 ``sentinel`` 类：类型上区分不了。"""
        assert type(UNSET) is type(MISSING)


class TestPickle:
    def test_roundtrip_keeps_identity(self):
        """可 pickle，且反序列化后仍是同一个对象。"""
        assert pickle.loads(pickle.dumps(UNSET)) is UNSET
        assert pickle.loads(pickle.dumps(MISSING)) is MISSING


class TestReload:
    def test_reload_creates_new_object(self):
        """重载不保证同一性：依赖它的代码不成立。

        放子进程里跑：reload 会换掉模块里的对象，留在本进程会污染同 worker
        的后续测试（后导入的拿新对象，先导入的还拿着旧的，比较就错位）。
        """
        code = ("import importlib, lectora.utils.sentinels as s\n"
                "before = s.UNSET\n"
                "after = importlib.reload(s).UNSET\n"
                "print(after is not before)\n")
        out = subprocess.run([sys.executable, "-c", code],
                             capture_output=True, text=True)
        assert out.returncode == 0, out.stderr
        assert out.stdout.strip() == "True"
