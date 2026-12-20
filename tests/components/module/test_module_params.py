# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""``module.params``：TypedDict → ``params_schema`` 的编译形状与元数据解包。"""
from __future__ import annotations

from typing import (Annotated, Literal, NotRequired, Required, TypedDict,
                    cast)

import pytest

from lectora.utils._typing import TypedDictType
from lectora.components.module.params import (Param, ParamProperty, ParamsSchema,
                               schema_from_typeddict)


def _props(schema: ParamsSchema) -> dict[str, ParamProperty]:
    return schema["properties"]


def _type(prop: ParamProperty) -> str:
    """``type`` 是可选键，先断言存在再下标。"""
    assert "type" in prop
    return prop["type"]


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
    """编译结果的 JSON 形状是对外契约，逐键一致。"""
    from lectora.components.module.builtins.export import TXT_RENDER

    assert schema_from_typeddict(_TxtParams) == {
        "properties": {"encoding": {
            "type": "string", "default": "utf-8",
            "examples": ["utf-8", "gbk", "gb18030", "utf-16", "utf-8-sig"]}}}
    assert TXT_RENDER.manifest.params_schema == schema_from_typeddict(_TxtParams)


def test_basic_type_mapping():
    schema = schema_from_typeddict(_Basic)
    props = _props(schema)
    assert _type(props["name"]) == "string"
    assert _type(props["count"]) == "integer"
    assert _type(props["ratio"]) == "number"
    assert _type(props["enabled"]) == "boolean"
    assert _type(props["tags"]) == "array"
    assert _type(props["extra"]) == "object"
    assert "required" in schema
    assert set(schema["required"]) == {
        "name", "count", "ratio", "enabled", "tags", "extra"}


def test_param_metadata():
    class _Params(TypedDict):
        mode: Annotated[str, Param(
            enum=("a", "b"), description="选择模式", default="a")]
        font: Annotated[str, Param(examples_from="get://fonts/local")]
        empty: Annotated[str, Param(default=None)]

    props = _props(schema_from_typeddict(_Params))
    assert props["mode"] == {
        "type": "string", "description": "选择模式",
        "enum": ["a", "b"], "default": "a"}
    assert "examples_from" in props["font"]
    assert props["font"]["examples_from"] == "get://fonts/local"
    assert "default" in props["empty"]
    assert props["empty"]["default"] is None


def test_optional_and_literal():
    class _Params(TypedDict):
        maybe: str | None
        pick: Literal["x", "y"]

    props = _props(schema_from_typeddict(_Params))
    assert _type(props["maybe"]) == "string"
    assert props["pick"] == {"type": "string", "enum": ["x", "y"]}


def test_total_false_uses_required_marker():
    class _Params(TypedDict, total=False):
        optional: str
        needed: Required[str]

    schema = schema_from_typeddict(_Params)
    assert "required" in schema
    assert schema["required"] == ["needed"]


def test_rejects_non_typeddict():
    with pytest.raises(TypeError):
        schema_from_typeddict(cast(TypedDictType, dict))
