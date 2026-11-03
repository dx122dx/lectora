# -*- coding: utf-8 -*-
"""导出格式的能力视图：可设置选项与默认值（选项知识只来自模块 manifest）。"""
from __future__ import annotations

from typing import Any, Optional, cast

from lectora.utils.console import get_logger
from lectora.facade import Facade, FacadeError
from lectora.components.module.module import ModuleView, ParamProperty
from lectora.components.security import TokenLike
from lectora.typecheck import FreeDict, check_meta
from .contracts import FormatField, FormatView
from .http_util import _as_dict, _as_dicts, _as_list

_log = get_logger("webview")


def _module_view(name: str, tok: Optional[TokenLike]) -> Optional[ModuleView]:
    """读一个模块的能力视图（``contributions.info``）。

    失败（无权限 / 未知模块）返回 ``None`` 并记 WARNING：调用方跳过该模块，
    不让整张格式表失败。
    """
    # 身份拆两段 <ns>/<id>（裸名按 builtin）
    ns, sep, bare = name.partition(":")
    if not sep:
        ns, bare = "builtin", name
    try:
        view = Facade(tok).contributions.info("module", ns, bare)
    except FacadeError as e:
        _log.warning("模块能力不可用 name=%r code=%s: %s",
                     name, e.code, e.message)
        return None
    # 登记项视图的三件套在外层，能力信息在 data 里（模块载荷 = ModuleView）
    payload = view.get("data")
    return cast(ModuleView, payload) if isinstance(payload, dict) else None


def _examples_from(uri: str, tok: Optional[TokenLike]) -> list[str]:
    """按 schema 声明的来源 URI 取建议值（如 ``get://fonts/local`` 的族名）。

    ``examples_from`` 本身是 manifest 里的**内部 URI**，这里走 ``invoke``
    逃生门读它（URI 语法不稳定，但这一份由宿主模块声明自带）。
    取不到（无权限 / 未知资源）→ ``[]`` 并记 WARNING：建议值缺失不该让整张
    格式表失败（选项本身仍然可用）。
    """
    resp = Facade(tok).invoke(uri)
    if not resp.ok:
        info = _as_dict(resp.data)
        _log.warning("建议值来源不可用 uri=%r code=%s: %s", uri,
                     info.get("code"), info.get("message"))
        return []
    out: list[str] = []
    for item in _as_dicts(resp.data):
        name = item.get("family")
        if isinstance(name, str) and name and name not in out:
            out.append(name)
    return out


def _field_view(key: str, prop: ParamProperty, tok: Optional[TokenLike],
                sources: dict[str, list[str]]) -> FormatField:
    """``params_schema.properties.<key>`` → :class:`FormatField`（只带已知键）。

    ``examples_from`` 声明的动态清单按调用者身份解析（``sources`` 按 URI 缓存，
    同一请求内 docx / pdf 只扫一次本机字体）。
    """
    field: FormatField = {"key": key}
    if "type" in prop:
        field["type"] = prop["type"]
    if "enum" in prop:
        field["enum"] = prop["enum"]
    if "examples" in prop:
        field["examples"] = prop["examples"]
    if "examples_from" in prop:
        uri = str(prop["examples_from"])
        if uri not in sources:
            sources[uri] = _examples_from(uri, tok)
        field["examples"] = sources[uri]      # 动态清单盖过 manifest 里的静态声明
    if "default" in prop:
        field["default"] = prop["default"]
    if "description" in prop:
        field["description"] = prop["description"]
    return field


def _formats_view(formats: Any, tok: Optional[TokenLike]) -> list[FormatView]:
    """格式定义 + **能力视图**（``/api/formats`` 的响应体，出口契约）。

    - ``fields``：该格式实际可设置的选项 = pipeline 各步模块 ``user_params``
      的并集（声明顺序、去重），每项带模块声明的 ``type`` / ``enum`` /
      ``examples`` / ``default``；UI 只显示、只提交这些键；
    - ``defaults``：pipeline 各步 ``params`` 的合并值（格式自带默认）。

    先读 pipeline，再依次读各模块的能力（内部 URI）——选项知识只来自模块
    manifest，这里不做任何硬编码：导出引擎 ``_merge_options`` 用同一份
    ``user_params`` 分发，二者天然一致。
    """
    cache: dict[str, Optional[ModuleView]] = {}
    sources: dict[str, list[str]] = {}
    out: list[FormatView] = []
    for fmt in _as_dicts(formats):
        fields: list[FormatField] = []
        seen: set[str] = set()
        defaults: FreeDict = {}
        for step in _as_dicts(fmt.get("pipeline")):
            name = step.get("module")
            if not isinstance(name, str) or not name:
                continue
            defaults.update(_as_dict(step.get("params")))
            if name not in cache:
                cache[name] = _module_view(name, tok)
            view = cache[name]
            if view is None:
                continue
            props = _as_dict(_as_dict(view.get("params_schema"))
                             .get("properties"))
            for key in _as_list(view.get("user_params")):
                if key in seen:
                    continue
                seen.add(key)
                known = check_meta(_as_dict(props.get(key)), ParamProperty,
                                   where=f"formats/{name}")
                fields.append(_field_view(str(key), known, tok, sources))
        out.append(FormatView(
            name=str(fmt.get("id") or ""),
            description=str(fmt.get("description") or ""),
            fields=fields,
            defaults=defaults,
        ))
    return out
