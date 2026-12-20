# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""Module / ModuleManifest。io 里的 kind 均为 qualified。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Generic, Optional, TypeVar, TypedDict

from lectora.typecheck import FreeDict
from lectora.utils.identifier import Identifier
from .bundle import Bundle, BundleGroup
from .context import ModuleContext
from .params import (ParamProperty, ParamsSchema, TypedDictType,
                     schema_from_typeddict)
from lectora.utils.permissions import resolve_placeholders
from .policy import ParallelPolicy, RetryPolicy


class ModuleView(TypedDict):
    """模块**能力视图**：``get://contribution/all/info/module/<ns>/<id>`` 的产出。

    与 :class:`ModuleManifest` 的区别：只含调用方要用的能力信息（可选参数 /
    io / 权限），不含 ``retry`` 之类运行期对象；可直接 JSON 化。
    产出入口唯一：:meth:`ModuleManifest.view`。
    """

    name: str
    namespace: str
    qualified_name: str
    description: str
    io: dict[str, str]
    user_params: list[str]          # 用户可调参数（导出/更新选项的唯一权威）
    params_schema: Optional[ParamsSchema]  # None = 模块未声明 params
    parallel_mode: str              # 复合 Bundle 的分派方式
    parallel_workers: int           # 组内并发上限（0 = 不限）
    parallel_exclusive: bool        # 严格全局串行（独占执行）
    uri_permissions: list[str]


def _qualify(kind: str, ns: str) -> str:
    if not kind:
        return kind
    if ":" in kind:
        return kind
    return f"{ns}:{kind}" if ns else kind


@dataclass
class ModuleManifest:
    #: 标识的裸名部分（``id`` 的本地部分，见 :attr:`identifier`）。
    id: str
    io: dict[str, str]
    # 组怎么吃 + 并发约束：raw 整组自行处理，serial / parallel 由 pipeline
    # 逐元素展开；``exclusive`` 表示该模块不得与任何执行重叠。
    # 必须显式声明：分派意图不能靠缺省静默决定。
    parallel: ParallelPolicy
    #: **供人读取**的名字（可省；展示层缺省回落 id）。
    name: str = ""
    description: str = ""
    user_params: list[str] = field(default_factory=list)
    retry: RetryPolicy = field(default_factory=RetryPolicy)
    namespace: str = ""
    # 本模块运行所需的 URI 权限（``{"ns"}`` / ``{"name"}`` 占位在
    # ``resolve_uri_permissions`` 里替换成来源命名空间 / 名字）。
    # 用于占位符 pipeline 派生最小权限 token —— 空的表示不用 URI。
    uri_permissions: tuple[str, ...] = ()
    #: 参数契约：模块声明的 TypedDict 类（字段挂 ``Annotated[..., Param(...)]``）。
    params: TypedDictType | None = None
    #: 编译产物：对外 JSON 形状（``ModuleView`` / UI 选项表 / ``$params_schema``）；
    #: ``None`` = 模块未声明 ``params``。
    params_schema: Optional[ParamsSchema] = field(
        default=None, init=False)

    def __post_init__(self) -> None:
        if self.params is not None:
            self.params_schema = schema_from_typeddict(self.params)

    @property
    def identifier(self) -> Identifier:
        return Identifier(self.namespace, self.id)

    @property
    def qualified_name(self) -> str:
        return self.identifier.qualified

    def view(self) -> ModuleView:
        """能力视图（``get://contribution/all/info/module/<ns>/<id>``；唯一构造点）。"""
        return ModuleView(
            name=self.id,                   # 能力视图的 name 仍是裸名（对外契约不变）
            namespace=self.namespace,
            qualified_name=self.qualified_name,
            description=self.description,
            io=dict(self.io),
            user_params=list(self.user_params),
            params_schema=self.params_schema,
            parallel_mode=self.parallel.mode,
            parallel_workers=self.parallel.workers,
            parallel_exclusive=bool(self.parallel.exclusive),
            uri_permissions=list(self.uri_permissions),
        )

    def resolve_uri_permissions(self, ns: str = "",
                                name: str = "") -> tuple[str, ...]:
        """把 ``uri_permissions`` 里的 ``{ns}`` / ``{name}`` 换成实际值。

        ns / name 为空时该项被丢弃（拼出来的授权模式没有意义）。实现见
        :func:`lectora.utils.permissions.resolve_placeholders` —— 脚本模型共用
        同一处，避免两套授权口径。
        """
        return resolve_placeholders(self.uri_permissions, ns, name)

    def bind_namespace(self, ns: str) -> None:
        self.namespace = ns
        self.io = {_qualify(k, ns): _qualify(v, ns)
                   for k, v in self.io.items()}

    def input_kind(self) -> str:
        return next(iter(self.io), "")

    def output_kind(self) -> str:
        return self.io.get(self.input_kind(), "")

    def accepts(self, kind: str) -> bool:
        return kind in self.io

    def validate_params(self, params: FreeDict) -> list[str]:
        errs: list[str] = []
        schema = self.params_schema
        if schema is None:
            return errs
        for k in (schema["required"] if "required" in schema else []):
            if k not in params or params[k] in (None, ""):
                errs.append(f"缺少必填参数: {k}")
        for k, prop in schema["properties"].items():
            if k not in params:
                continue
            v = params[k]
            if v is None:
                continue
            ty = prop.get("type")
            if ty == "integer" and not isinstance(v, int):
                errs.append(f"{k} 应为整数")
            elif ty == "number" and not isinstance(v, (int, float)):
                errs.append(f"{k} 应为数字")
            elif ty == "string" and not isinstance(v, str):
                errs.append(f"{k} 应为字符串")
            elif ty == "boolean" and not isinstance(v, bool):
                errs.append(f"{k} 应为布尔")
            elif ty == "array" and not isinstance(v, list):
                errs.append(f"{k} 应为数组")
            elif ty == "object" and not isinstance(v, dict):
                errs.append(f"{k} 应为对象")
        return errs


#: 模块的入参 / 产出：单个 Bundle、复合 Bundle（组）或 None。
#: ``meta`` 不参与约束：``_MetaT`` 落在可变字段上因而不变，裸写
#: ``Bundle[Any]`` 会展开成 ``Bundle[Any, Mapping[str, Any]]``，而各模块返回的
#: meta 是自己的 TypedDict / ``dict``，收窄只会挡住赋值。
Payload = Bundle[Any, Any] | BundleGroup[Any, Any] | None


_ParamsT = TypeVar("_ParamsT", default=Any)


@dataclass
class Module(Generic[_ParamsT]):
    manifest: ModuleManifest
    # 注解按完整 ctx 声明；插件模块实际收到的是收窄的 PluginContext 门面
    # （同一接口的子集，见 lectora/pipeline/steps.py::run_steps 与
    # lectora/module/context.py::PluginContext）。``_ParamsT`` 由 run 的 ctx
    # 注解驱动：``ctx: ModuleContext[XxxParams]`` 即收窄 ``ctx.params``。
    run: Callable[[Payload, ModuleContext[_ParamsT]], Payload]


__all__ = ["Module", "ModuleManifest", "ParamsSchema", "ParamProperty"]