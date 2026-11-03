# -*- coding: utf-8 -*-
"""数据源与导出格式模型。"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Iterable, Optional, cast

from ..core.identifier import BUILTIN_NAMESPACE, Identifier
from .adapters import to_bool
from .contracts import FormatItem, MethodSpec, SourceItem
from .errors import ConfigError, FormatConfigError, SourceConfigError
from .io import _as_path_list, _load_json_list

if TYPE_CHECKING:  # 仅类型：plugin 侧运行期依赖 lectora.config
    from ..plugin.registry import PluginRegistry


@dataclass(frozen=True)
class UpdatePolicy:
    """源更新策略（时间单位秒；``0`` = 不限制）。"""

    #: 距上次成功多久算到期。
    interval: float = 0.0
    #: 距上次尝试（含失败）的最小间隔。
    minimal_interval: float = 0.0
    #: 单源更新的协作式取消时限。
    timeout: float = 0.0
    #: 连续失败上限；超过后跳过该源，直到版本变化或显式放行。
    max_failures: int = 0


@dataclass
class SourceInfo:
    #: 标识的裸名部分（``id`` 的本地部分，见 :attr:`identifier`）。
    id: str
    #: **供人读取**的名字（可空 —— 例如还不知道书名的数据源）；展示层回落 ``id``。
    name: str = ""
    description: str = ""
    path: str = "."
    #: 取数方式：``{"type": ..., "params": {...}}``；也接受把 param 平铺在同一层。
    method: MethodSpec = field(default_factory=lambda: cast(MethodSpec, {}))
    pipeline: Optional[list] = None
    parallel: Optional[bool] = None
    #: 标签（裸名已按源自身命名空间补齐）；用于 ``sources update -t`` 筛选。
    tags: list[Identifier] = field(default_factory=list)
    update_policy: UpdatePolicy = field(default_factory=UpdatePolicy)
    #: 源定义版本；与 lock 记录不一致即视为过期。
    version: int = 0
    namespace: str = "builtin"

    @property
    def identifier(self) -> Identifier:
        return Identifier(self.namespace, self.id)

    @property
    def qualified_name(self) -> str:
        return self.identifier.qualified

    @property
    def type(self) -> str:
        return str(self.method.get("type") or "")

    @property
    def params(self) -> dict[str, object]:
        p = self.method.get("params")
        if isinstance(p, dict):
            return dict(p)
        return {k: v for k, v in self.method.items() if k != "type"}


def normalize_pipeline(raw: list) -> list:
    """把 pipeline 定义里的 str 项转成 ``{"module": ..., "params": {}}``。

    - ``"get-web"`` → ``{"module": "get-web", "params": {}}``
    - dict 项：确保有 ``params``（dict）；缺则补 ``{}``
    - 其它类型原样保留（让 parse_pipeline 报错）

    幂等。**在外部 JSON 读入时就调用**，后续代码永远看到 dict。
    """
    if not isinstance(raw, list):
        return raw
    out: list = []
    for item in raw:
        if isinstance(item, str):
            out.append({"module": item, "params": {}})
        elif isinstance(item, dict):
            d = dict(item)
            params = d.get("params")
            if not isinstance(params, dict):
                d["params"] = {}
            out.append(d)
        else:
            out.append(item)
    return out


def _seconds(raw: Any) -> float:
    """非负秒数；缺省 / 非法 / 非正一律 0（= 不限制）。"""
    if isinstance(raw, bool) or raw is None:
        return 0.0
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return 0.0
    return value if value > 0 else 0.0


def _count(raw: Any) -> int:
    """非负整数；缺省 / 非法 / 非正一律 0（= 不限制）。"""
    if isinstance(raw, bool) or raw is None:
        return 0
    try:
        return max(int(raw), 0)
    except (TypeError, ValueError):
        return 0


def parse_update_policy(raw: Any) -> UpdatePolicy:
    """``update_policy`` 原值 → :class:`UpdatePolicy`（非对象 = 全缺省）。"""
    if not isinstance(raw, dict):
        return UpdatePolicy()
    return UpdatePolicy(
        interval=_seconds(raw.get("interval")),
        minimal_interval=_seconds(raw.get("minimal_interval")),
        timeout=_seconds(raw.get("timeout")),
        max_failures=_count(raw.get("max_failures")),
    )


def parse_tags(raw: Any, *, namespace: str, source: str) -> list[Identifier]:
    """``tags`` 原值 → 标识符列表（裸名按 ``namespace`` 补齐，去重保序）。"""
    if raw is None:
        return []
    if not isinstance(raw, (list, tuple)):
        raise SourceConfigError(f"数据源 {source} 的 tags 必须是数组")
    out: list[Identifier] = []
    for item in raw:
        text = str(item or "").strip()
        if not text:
            continue
        try:
            ident = Identifier.parse(text, default_namespace=namespace)
        except ValueError as e:
            raise SourceConfigError(
                f"数据源 {source} 的 tag 非法：{text!r}（{e}）") from e
        if ident not in out:
            out.append(ident)
    return out


def source_from_item(item: dict, *,
                     namespace: str = BUILTIN_NAMESPACE) -> SourceInfo:
    """把 sources.json 里的一项转成 ``SourceInfo``。

    - ``id`` 可写 ``ns:bare``（与模块引用 / 导出格式同一套命名）：里面带 ``:``
      时以它为准，否则用默认 ``namespace``（本地配置 = builtin，插件配置 =
      插件命名空间）；
    - ``name`` 是**人读名**（如书名），原样带过来、不参与解析；
    - pipeline 里的 str 项在此归一化为 ``{"module": ..., "params": {}}``，
      后续代码永远看到 dict。
    """
    raw_id = str(item.get("id") or "").strip()
    if not raw_id:
        # 不拿 name 兜底：静默接受会让缺 id 表现为「数据源全没了」
        legacy = str(item.get("name") or "").strip()
        hint = "（旧字段 name 不再作标识）" if legacy else ""
        raise SourceConfigError(
            f"数据源缺少 id{hint}：把 \"name\" 改成 \"id\"；人读名另写在 "
            f"\"name\"（可省）")
    try:
        ident = Identifier.parse(raw_id, default_namespace=namespace)
    except ValueError as e:
        raise SourceConfigError(
            f"数据源 id 非法：{raw_id!r}（{e}）") from e

    method_raw = item.get("method")
    method = cast(
        MethodSpec, method_raw if isinstance(method_raw, dict) else {})

    pipeline_raw = item.get("pipeline")
    pipeline: Optional[list] = None
    if isinstance(pipeline_raw, list):
        pipeline = normalize_pipeline(pipeline_raw)

    parallel: Optional[bool] = None
    if "parallel" in item:
        parallel = to_bool(item.get("parallel"))

    return SourceInfo(
        id=ident.name,
        name=str(item.get("name") or "").strip(),
        # null / 空串一律按"缺省"处理：str(None) 会得到字面量 "None"
        description=str(item.get("description") or ""),
        path=str(item.get("path") or "."),
        method=method,
        pipeline=pipeline,
        parallel=parallel,
        tags=parse_tags(item.get("tags"), namespace=ident.namespace,
                        source=raw_id),
        update_policy=parse_update_policy(item.get("update_policy")),
        version=_count(item.get("version")),
        namespace=ident.namespace,
    )


# =========================================================================== #
# 加载器
# =========================================================================== #

def load_sources(
        sources_files: str | Path | Iterable[str | Path]) -> list[SourceInfo]:
    out: list[SourceInfo] = []
    for p in _as_path_list(sources_files):
        if not p.is_file():
            continue
        try:
            raw = _load_json_list(p, kind="数据源", schema=SourceItem)
            out.extend(source_from_item(item) for item in raw)
        except ConfigError as e:
            raise SourceConfigError(str(e), path=p) from e
    return out


def normalize_formats(items: list[dict[str, Any]], *,
                      namespace: str = BUILTIN_NAMESPACE) -> list[FormatItem]:
    """归一导出格式：``id`` → ``ns:bare``，``pipeline`` str 项 → dict。

    与数据源同一套命名（``Identifier``）：裸名按 ``namespace`` 补齐（本地
    配置 = ``builtin``，插件配置 = 插件命名空间）；非法 id 早失败。返回**新**
    dict（不改调用方数据）。``name``（人读名）与 ``description`` 原样带过。
    """
    out: list[FormatItem] = []
    for item in items:
        if not isinstance(item, dict):
            raise ConfigError(f"导出格式项必须是对象：{item!r}")
        raw_id = str(item.get("id") or "").strip()
        if not raw_id:
            raise ConfigError(
                "导出格式缺少 id（旧字段 name 不再作标识）：把 \"name\" 改成 "
                "\"id\"；人读名另写在 \"name\"（可省）")
        try:
            ident = Identifier.parse(raw_id, default_namespace=namespace)
        except ValueError as e:
            raise ConfigError(f"导出格式 id 非法：{raw_id!r}（{e}）") from e
        # 上面的 raw_id 非空校验 + 归一就是 FormatItem 的 ``id: str`` 契约
        fmt = cast("FormatItem", dict(item))
        fmt["id"] = ident.qualified
        pl = fmt.get("pipeline")
        if isinstance(pl, list):
            fmt["pipeline"] = normalize_pipeline(pl)
        out.append(fmt)
    return out


def load_formats(config_files: str | Path | Iterable[str | Path], *,
                 namespace: str = BUILTIN_NAMESPACE) -> list[FormatItem]:
    """读导出格式：``id`` 归一成 ``ns:bare``，pipeline 归一成 dict 列表。"""
    out: list[FormatItem] = []
    for p in _as_path_list(config_files):
        if not p.is_file():
            continue
        try:
            raw = _load_json_list(p, kind="导出格式", schema=FormatItem)
            out.extend(normalize_formats(raw, namespace=namespace))
        except ConfigError as e:
            raise FormatConfigError(str(e), path=p) from e
    return out


def collect_sources(files: str | Path | Iterable[str | Path],
                    registry: Optional["PluginRegistry"] = None,
                    ) -> list[SourceInfo]:
    """文件里的数据源 + 插件贡献（本地在前、插件在后）。"""
    base = load_sources(files)
    if registry is not None:
        base = base + list(registry.sources)
    return base


def collect_formats(files: str | Path | Iterable[str | Path],
                    registry: Optional["PluginRegistry"] = None,
                    ) -> list[FormatItem]:
    """文件里的导出格式 + 插件贡献（本地在前、插件在后）。"""
    base = load_formats(files)
    if registry is not None:
        base = base + list(registry.formats)
    return base


def format_identifier(fmt: FormatItem) -> Identifier:
    """格式的命名标识（``id`` 的 ``ns:bare``；裸名按 ``builtin``）。"""
    return Identifier.parse(str(fmt.get("id") or ""),
                            default_namespace=BUILTIN_NAMESPACE)


def find_format(formats: list[FormatItem],
                fmt_name: str) -> Optional[FormatItem]:
    """按 ``ns:bare`` 查找（裸名按 ``builtin`` 补齐）；未找到 → ``None``。"""
    try:
        want = Identifier.parse(str(fmt_name or ""),
                                default_namespace=BUILTIN_NAMESPACE)
    except ValueError:
        return None
    for f in formats:
        try:
            if format_identifier(f) == want:
                return f
        except ValueError:          # 名字非法的项跳过（读入时已拦）
            continue
    return None


__all__ = [
    "SourceInfo", "UpdatePolicy", "parse_tags", "parse_update_policy",
    "source_from_item", "load_sources", "normalize_pipeline",
    "normalize_formats", "load_formats", "collect_sources", "collect_formats",
    "format_identifier", "find_format",
]
