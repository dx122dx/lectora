# -*- coding: utf-8 -*-
"""``module.params``：TypedDict → ``params_schema`` 的编译形状与元数据解包。"""
from __future__ import annotations

from typing import Annotated, Literal, NotRequired, Required, TypedDict

import pytest

from src.module.params import Param, schema_from_typeddict


class _TxtParams(TypedDict, total=False):
    encoding: Annotated[str, Param(
        default="utf-8",
        examples=("utf-8", "gbk", "gb18030", "utf-16", "utf-8-sig"))]


class _Basic(TypedDict):
    name: str
    count: int
    ratio: float
    enabled: bool
    tags: list[str]
    extra: dict[str, str]
    note: NotRequired[str]


def test_txt_schema_matches_manifest_shape():
    """编译结果与改造前的 JSON 形状逐键一致（对外契约不变）。"""
    from src.builtins.export import TXT_RENDER

    assert schema_from_typeddict(_TxtParams) == {
        "properties": {"encoding": {
            "type": "string", "default": "utf-8",
            "examples": ["utf-8", "gbk", "gb18030", "utf-16", "utf-8-sig"]}}}
    assert TXT_RENDER.manifest.params_schema == schema_from_typeddict(_TxtParams)


def test_basic_type_mapping():
    schema = schema_from_typeddict(_Basic)
    props = schema["properties"]
    assert props["name"]["type"] == "string"
    assert props["count"]["type"] == "integer"
    assert props["ratio"]["type"] == "number"
    assert props["enabled"]["type"] == "boolean"
    assert props["tags"]["type"] == "array"
    assert props["extra"]["type"] == "object"
    assert set(schema["required"]) == {
        "name", "count", "ratio", "enabled", "tags", "extra"}


def test_param_metadata():
    class _Params(TypedDict):
        mode: Annotated[str, Param(
            enum=("a", "b"), description="选择模式", default="a")]
        font: Annotated[str, Param(examples_from="get://fonts/local")]
        empty: Annotated[str, Param(default=None)]

    props = schema_from_typeddict(_Params)["properties"]
    assert props["mode"] == {
        "type": "string", "description": "选择模式",
        "enum": ["a", "b"], "default": "a"}
    assert props["font"]["examples_from"] == "get://fonts/local"
    assert props["empty"]["default"] is None


def test_optional_and_literal():
    class _Params(TypedDict):
        maybe: str | None
        pick: Literal["x", "y"]

    props = schema_from_typeddict(_Params)["properties"]
    assert props["maybe"]["type"] == "string"
    assert props["pick"] == {"type": "string", "enum": ["x", "y"]}


def test_total_false_uses_required_marker():
    class _Params(TypedDict, total=False):
        optional: str
        needed: Required[str]

    schema = schema_from_typeddict(_Params)
    assert schema["required"] == ["needed"]


def test_rejects_non_typeddict():
    with pytest.raises(TypeError):
        schema_from_typeddict(dict)
