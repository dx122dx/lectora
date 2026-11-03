# -*- coding: utf-8 -*-
"""typecheck 边界校验与模式机制的单元测试。

不依赖 typeguard hook（边界函数由 ``_mode`` 驱动），因此可在 productive /
optimized 下安全运行；trace / debug 的 hook 行为由 ``test_typemode.py`` 覆盖。
"""
import pytest

from lectora.typecheck import (Mode, check_in, check_meta, check_out, clear_records,
                          is_meta, meta_errors, records, set_mode, set_strict)


class _Point:
    x: int
    y: int


@pytest.fixture(autouse=True)
def _reset():
    clear_records()
    yield
    set_mode(Mode.PRODUCTIVE)
    set_strict(False)
    clear_records()


def test_mode_constants():
    assert Mode.TRACE == "trace"
    assert Mode.DEBUG == "debug"
    assert Mode.PRODUCTIVE == "productive"
    assert Mode.OPTIMIZED == "optimized"


# ---- is_meta / meta_errors（已知键宽容，未知键放行）----------------------

def test_is_meta_default_dict_pass_through():
    # 不带 schema：恒真、窄化为 dict
    assert is_meta({}) is True
    assert is_meta({"a": 1}) is True
    assert is_meta(123) is False


def test_is_meta_known_keys_tolerant():
    fm = {"title": "x", "author": "y", "custom": 1}
    assert is_meta(fm, dict) is True  # dict 退化为透传
    # 用一个简单契约：title 必填 str，extra 放行
    from typing import TypedDict

    class Fm(TypedDict):
        title: str
    assert is_meta(fm, Fm) is True


def test_is_meta_rejects_type_error():
    from typing import TypedDict

    class Fm(TypedDict):
        title: str
    assert is_meta({"title": 123}, Fm) is False
    assert meta_errors({"title": 123}, Fm) == ["键 'title' 期望 str，实际 int"]


def test_is_meta_required_missing():
    from typing import TypedDict

    class Fm(TypedDict):
        title: str
    assert is_meta({}, Fm) is False
    assert any("title" in e for e in meta_errors({}, Fm))


# ---- check_in / check_out（trycast，封闭 payload）------------------------

def test_check_in_valid_returns_value():
    set_mode(Mode.PRODUCTIVE)
    v = {"title": "x"}
    assert check_in(v, dict) is v


def test_check_in_invalid_records_and_passthrough():
    from typing import TypedDict

    class Fm(TypedDict):
        title: str
    set_mode(Mode.PRODUCTIVE)
    bad = {"title": 123}
    out = check_in(bad, Fm, where="t")
    assert out is bad  # 告警期：原样返回，不改数据
    assert len(records()) >= 1


def test_check_in_optimized_passthrough():
    from typing import TypedDict

    class Fm(TypedDict):
        title: str
    set_mode(Mode.OPTIMIZED)
    bad = {"title": 123}
    assert check_in(bad, Fm, where="t") is bad
    assert records() == ()  # optimized 不校验


def test_check_in_strict_raises():
    from typing import TypedDict

    class Fm(TypedDict):
        title: str
    set_mode(Mode.PRODUCTIVE)
    set_strict(True)
    with pytest.raises(Exception):
        check_in({"title": 123}, Fm, where="t")


# ---- check_meta（开放文档，已知键宽容）----------------------------------

def test_check_meta_tolerates_unknown_keys():
    from typing import TypedDict

    class Doc(TypedDict, total=False):
        name: str
    set_mode(Mode.PRODUCTIVE)
    doc = {"name": "a", "extra": 1}
    assert check_meta(doc, Doc, where="doc") is doc
    assert records() == ()


def test_check_meta_records_mismatch():
    from typing import TypedDict

    class Doc(TypedDict, total=False):
        name: str
    set_mode(Mode.PRODUCTIVE)
    check_meta({"name": 123}, Doc, where="doc")
    assert len(records()) >= 1


def test_check_meta_optimized_silent():
    from typing import TypedDict

    class Doc(TypedDict, total=False):
        name: str
    set_mode(Mode.OPTIMIZED)
    check_meta({"name": 123}, Doc, where="doc")
    assert records() == ()
