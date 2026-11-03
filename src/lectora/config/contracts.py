# -*- coding: utf-8 -*-
"""外部 JSON 文档契约（TypedDict）。

这些文档来自 data/ 下的配置文件，可能携带未知键（plugin 扩展、未来字段），
因此**不**用 trycast（拒绝未知键），而用 :func:`lectora.typecheck.check_meta`
做「已知键宽容」校验。字段仍存 ``dict[str, Any]`` / ``list[dict]``，契约只
作文档 + 已知键校验。
"""
from __future__ import annotations

from typing import Any, NotRequired, TypedDict


class AuthGroupSpec(TypedDict):
    """单个权限组（``server.auth.groups.<组名>``）的已知键契约。

    ``permission`` 是 gitignore 风格**通配符**模式列表（不是"前缀"）：
    ``*`` 不跨 ``/``、``**`` 跨、``?`` 单字符；普通路径按目录语义命中其后代。
    """
    label: str
    permission: list[str]
    type: str


class MethodSpec(TypedDict, total=False):
    """sources.json 里 ``method`` 的已知键。"""

    type: str
    params: dict[str, Any]


class PipelineStepDef(TypedDict, total=False):
    """pipeline 单步（归一化后的形态：``{"module", "params"}``）。"""

    module: str
    params: dict[str, Any]


# pipeline 单步的**原始形态**（归一化前）：模块名字符串，或任意 dict 步骤。
# 边界校验发生在 ``normalize_pipeline`` 之前，故契约只要求「list[str | dict]」，
# 真正的结构校验由归一化逻辑负责（非法步会抛 ConfigError）。
PipelineStepRaw = str | dict[str, Any]


class UpdatePolicyItem(TypedDict, total=False):
    """sources.json 里 ``update_policy`` 的已知键（时间单位秒；``0`` = 不限制）。"""

    interval: float          # 距上次成功多久算到期
    minimal_interval: float  # 距上次尝试（含失败）的最小间隔
    timeout: float           # 单源更新的协作式取消时限
    max_failures: int        # 连续失败上限


class SourceItem(TypedDict):
    """sources.json 的单条数据源：**``id`` + ``name`` + ``description``**。

    - ``id``：唯一标识，与模块引用 / 导出格式同一套命名（可写 ``ns:bare``；裸名
      按 ``namespace`` 补齐）；
    - ``name``：**供人读取**的名字（如书名「明朝败家子」），可省（缺省展示回落 id）；
    - ``description``：一句话说明（**不放名称** —— 名称去 ``name``）；
    - ``tags``：标签列表（裸名按源自身命名空间补齐），供 ``sources update -t`` 筛选；
    - ``update_policy``：更新策略，缺省全 0 = 不节流；
    - ``version``：源定义版本；与 lock 记录不一致即视为过期。
    """

    id: str                                     # 必填；ns:bare
    name: NotRequired[str]                      # 人读名（可省）
    description: NotRequired[str]
    path: NotRequired[str]
    method: NotRequired[MethodSpec]
    pipeline: NotRequired[list[PipelineStepRaw]]
    parallel: NotRequired[bool]
    tags: NotRequired[list[str]]
    update_policy: NotRequired[UpdatePolicyItem]
    version: NotRequired[int]
    namespace: NotRequired[str]


class FormatItem(TypedDict):
    """exports.json 的单条导出格式：**``id`` + ``name`` + ``description``**。

    ``id`` 与数据源 / 模块引用同一套命名（``ns:bare``）：写 ``builtin:docx``；
    裸名按 ``builtin`` 解析（读入后统一归一成 ``ns:bare``，见
    :func:`normalize_formats`）。``name`` 是人读名（可省），``description`` 是说明。
    """

    id: str                                     # 必填；ns:bare
    name: NotRequired[str]                      # 人读名（可省）
    description: NotRequired[str]
    pipeline: NotRequired[list[PipelineStepRaw]]


__all__ = [
    "AuthGroupSpec", "MethodSpec", "PipelineStepDef", "PipelineStepRaw",
    "SourceItem", "FormatItem",
]
