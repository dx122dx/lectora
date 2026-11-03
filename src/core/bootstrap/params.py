# -*- coding: utf-8 -*-
"""组件参数容器。

属性名与 Session 的 ``@field`` 字段名一一对应，值是**该组件自己的 dict**
（字段形状由组件边上的 ``TypedDict`` 声明，不在此层重复）。
"""
from __future__ import annotations

from types import SimpleNamespace


class ComponentParams(SimpleNamespace):
    """``session.<field>`` → 该组件的构造参数 dict。"""


__all__ = ["ComponentParams"]
