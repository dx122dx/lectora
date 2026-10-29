# -*- coding: utf-8 -*-
"""Module / ModuleManifest。io 里的 kind 均为 qualified。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, TypedDict

from ..core.identifier import Identifier
from ..core.parallel import ParallelPolicy
from ..core.retry import RetryPolicy
from ..core.types import Bundle, BundleGroup
from .context import ModuleContext
from .permissions import resolve_placeholders


class ParamProperty(TypedDict, total=False):
    """``ParamsSchema.properties`` 单个参数属性的已知键（JSON Schema 词表）。

    - ``enum``：**闭合**取值集 —— 模块只认这几个值（UI 渲染成固定下拉）；
    - ``examples``：**建议**值 —— 可选可自定义（不代表模块的能力上限，
      例如 txt-render 的 encoding 能写任何 Python 编解码名）；
    - ``examples_from``：建议值的**来源内部 URI**（动态清单，如本机字体
      ``get://fonts/local``）—— 本机相关的清单不适合写死在 manifest 里，
      由展示 / 渲染方按调用者身份去解析；
    - ``default``：缺省值（UI 初始值 / 未传时模块内部的兜底）。
    """

    type: str                       # "string" | "integer" | "number" |
                                    # "boolean" | "array" | "object"
    description: str
    enum: list[Any]                 # 闭合取值集
    examples: list[Any]             # 建议值（开放，不构成限制）
    examples_from: str              # 建议值来源（内部 URI）
    default: Any                    # 缺省值


class ParamsSchema(TypedDict, total=False):
    """``ModuleManifest.params_schema`` 的已知键契约。

    开放形态（已知键见 :class:`ParamProperty`，未知键保留），故字段仍存
    ``dict[str, Any]``，仅作文档 + 已知键校验（:func:`src.typecheck.is_meta`）。
    """

    required: list[str]
    properties: dict[str, ParamProperty]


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
    params_schema: dict[str, Any]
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
    #: **供人读取**的名字（可省；展示层缺省回落 id）。
    name: str = ""
    description: str = ""
    # 开放形态：见 :class:`ParamsSchema`（已知键契约，未知键保留）
    params_schema: dict[str, Any] = field(default_factory=dict)
    user_params: list[str] = field(default_factory=list)
    # 复合 Bundle 怎么吃 + 并发约束：raw 整组自行处理，serial / parallel 由
    # pipeline 逐元素展开；``exclusive`` 表示该模块不得与任何执行重叠。
    # 不声明 = 逐元素串行、可并发。
    parallel: ParallelPolicy = field(default_factory=ParallelPolicy)
    retry: RetryPolicy = field(default_factory=RetryPolicy)
    namespace: str = ""
    # 本模块运行所需的 URI 权限（``{"ns"}`` / ``{"name"}`` 占位在
    # ``resolve_uri_permissions`` 里替换成来源命名空间 / 名字）。
    # 用于占位符 pipeline 派生最小权限 token —— 空的表示不用 URI。
    uri_permissions: tuple[str, ...] = ()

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
            params_schema=dict(self.params_schema),
            parallel_mode=self.parallel.mode,
            parallel_workers=self.parallel.workers,
            parallel_exclusive=bool(self.parallel.exclusive),
            uri_permissions=list(self.uri_permissions),
        )

    def resolve_uri_permissions(self, ns: str = "",
                                name: str = "") -> tuple[str, ...]:
        """把 ``uri_permissions`` 里的 ``{ns}`` / ``{name}`` 换成实际值。

        ns / name 为空时该项被丢弃（拼出来的授权模式没有意义）。实现见
        :func:`..module.permissions.resolve_placeholders` —— 脚本模型共用同一处，
        避免两套授权口径。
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

    def validate_params(self, params: dict[str, Any]) -> list[str]:
        errs: list[str] = []
        schema = self.params_schema or {}
        for k in schema.get("required") or []:
            if k not in params or params[k] in (None, ""):
                errs.append(f"缺少必填参数: {k}")
        for k, prop in (schema.get("properties") or {}).items():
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


@dataclass
class Module:
    manifest: ModuleManifest
    # 模块可能收到单个 Bundle、复合 Bundle（组）或 None，产出同样是三者之一。
    # 注解按完整 ctx 声明；插件模块实际收到的是收窄的 PluginContext 门面
    # （同一接口的子集，见 src/pipeline/steps.py::run_steps 与
    # src/module/context.py::PluginContext）。
    run: Callable[[Bundle | BundleGroup | None, ModuleContext],
                  "Bundle | BundleGroup | None"]


__all__ = ["Module", "ModuleManifest", "ParamsSchema", "ParamProperty"]

#: 沙箱可见：插件模块的基类、声明与参数模式，都是纯数据结构。
__safe__ = ["Module", "ModuleManifest", "ParamsSchema", "ParamProperty"]