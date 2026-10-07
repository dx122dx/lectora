# -*- coding: utf-8 -*-
"""本地贡献覆盖层：用户 / 脚本追加的**数据型**贡献。

落点 ``assets/local/plugins/<ns>/contributions.json``（复用 ``AssetRef`` 的
``plugins`` 类别 → ``local/plugins/<ns>/<rel>``，因此不需要新增 URI 类别、也不动
资源寻址的安全边界；对应内部寻址形态 ``assets/plugins/<ns>/contributions.json``）。

**为什么要有这一层**：脚本给插件「加一本书」（新增一条数据源）时不能写插件目录
—— 插件目录是代码、参与信任指纹（``compute_hash``），写它会让每次操作都要求
重新确认信任。数据型贡献因此落在独立的本地区：插件自带声明保持只读、指纹稳定，
本地内容与插件内容在列表 / 详情里同样可见，并靠 ``source`` 标注区分来源。

**安全红线**：覆盖层是**数据文件**，只放行类别表里 ``overlay_safe`` 的类别
（数据源 / 导出格式）。出现引用型类别（modules / bundles）或脚本一律
``ConfigError`` —— 否则「往 assets 里放个 JSON」就等于往进程里注入可执行引用。

**与 ``provides`` 的差别**：键（复数类别名）与换算口径共用（同一个
``items_to_contributions``），但取值是**内联条目数组**而不是文件路径数组 ——
覆盖层要能自包含，不再指向第二个文件。写入只经 :func:`upsert_overlay`
（脚本上下文的唯一写入口），命名空间固定为所属插件、禁止跨命名空间写入。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ..core.config import ConfigError, write_json_atomic
from ..core.paths import has_dotdot
from ..resource.origins import AssetRef
from .contribution import Contribution, source_overlay
from .kinds import (KIND_SPECS, KIND_SPECS_BY_KEY, items_to_contributions,
                    overlay_keys)

#: 覆盖层文件名（位于插件的「插件级数据」目录下，与插件目录里的声明互不相干）。
FILENAME = "contributions.json"


def overlay_path(assets_dir: str | Path, ns: str) -> Path:
    """``assets/local/plugins/<ns>/contributions.json``。

    走 ``AssetRef``（URI 语义 → FS 布局的唯一映射点）：目录布局与包含性检查都不
    在本地重写一遍。``ns`` 另做一次形态校验 —— 这是个**可写**路径，纵深防御。
    """
    if not ns or has_dotdot(ns) or "/" in ns or "\\" in ns:
        raise ConfigError(f"插件命名空间非法：{ns!r}")
    return AssetRef(category="plugins", key=ns, rel=FILENAME).locate(
        Path(assets_dir))


def _read_raw(path: Path) -> Any:
    """读覆盖层原始 JSON：不存在 / 空文件 → ``{}``；坏 JSON → ``ConfigError``。"""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    except OSError as e:
        raise ConfigError(f"覆盖层读取失败 {path}：{e}") from e
    if not text.strip():
        return {}
    try:
        return json.loads(text)
    except json.JSONDecodeError as e:
        raise ConfigError(
            f"覆盖层不是合法 JSON {path}：{e.msg}"
            f"（第 {e.lineno} 行第 {e.colno} 列）") from e


def parse_overlay(raw: Any, ns: str, *, where: str) -> list[Contribution]:
    """覆盖层 JSON → 贡献（白名单与结构校验；读取与写入共用同一条口径）。"""
    if raw is None:
        return []
    if not isinstance(raw, dict):
        raise ConfigError(f"{where} 顶层必须是对象：{type(raw).__name__}")
    out: list[Contribution] = []
    for key, value in raw.items():
        spec = KIND_SPECS_BY_KEY.get(str(key))
        if spec is None:
            raise ConfigError(
                f"{where} 里有未知类别 {key!r}"
                f"（可用：{'、'.join(sorted(KIND_SPECS_BY_KEY))}）")
        if not spec.overlay_safe:
            raise ConfigError(
                f"{where} 不允许类别 {key!r}：覆盖层是数据文件，只放行数据型"
                f"类别（{'、'.join(overlay_keys())}）—— 引用型类别与脚本会把"
                f"可执行引用注入进程")
        items = _items_of(value, where=f"{where}.{key}")
        out.extend(items_to_contributions(spec.kind, items, ns,
                                         source=source_overlay(ns)))
    return out


def load_overlay(assets_dir: str | Path, ns: str) -> list[Contribution]:
    """读某插件的覆盖层贡献（文件不存在 → ``[]``）。

    失败**抛错不吞**：覆盖层是声明式数据，坏了必须让人看见 —— 静默忽略的表现
    是「我加的那本书莫名不见了」。调用方（loader）会把它记进插件状态。
    """
    path = overlay_path(assets_dir, ns)
    return parse_overlay(_read_raw(path), ns, where=f"overlay:{ns}")


def upsert_overlay(assets_dir: str | Path, ns: str, kind: str,
                   item: dict) -> Path:
    """把一条内联条目写进覆盖层（脚本上下文的**唯一写入口**）。

    - 只接受数据型类别（白名单与读取同源）；
    - 条目换算出的标识必须落在 ``ns`` 里 —— 挡住 ``name: "other:x"`` 这类
      跨命名空间注入；
    - 同标识**替换**、否则追加；写盘走 ``write_json_atomic``（原子写）。

    返回写入的文件路径。
    """
    spec = KIND_SPECS.get(kind)
    if spec is None:
        raise ConfigError(f"未知贡献类别：{kind!r}")
    if not spec.overlay_safe:
        raise ConfigError(
            f"类别 {spec.key!r} 不允许写入覆盖层（只放行数据型类别："
            f"{'、'.join(overlay_keys())}）")
    if not isinstance(item, dict):
        raise ConfigError(f"覆盖层条目必须是对象：{type(item).__name__}")

    contribs = items_to_contributions(kind, [item], ns,
                                     source=source_overlay(ns))
    if len(contribs) != 1:              # 不变式：一条内联条目 = 一件贡献
        raise ConfigError("一条覆盖层条目必须恰好产出一件贡献")
    ident = contribs[0].ident
    if ident.namespace != ns:
        raise ConfigError(
            f"覆盖层只能写本插件命名空间（{ns}）：条目标识是 {ident}")

    path = overlay_path(assets_dir, ns)
    raw = _read_raw(path)
    if not isinstance(raw, dict):
        raise ConfigError(f"覆盖层顶层必须是对象：{path}")
    items = raw.get(spec.key)
    if items is None:
        items = []
        raw[spec.key] = items
    if not isinstance(items, list):
        raise ConfigError(f"覆盖层 {path} 的 {spec.key!r} 不是数组")

    for i, old in enumerate(items):
        if not isinstance(old, dict):
            continue                    # 坏条目留给 load_overlay 报错
        try:
            got = items_to_contributions(kind, [old], ns,
                                         source=source_overlay(ns))
        except (ConfigError, ValueError):
            continue
        if got and got[0].ident == ident:
            items[i] = item             # 同标识 → 替换
            break
    else:
        items.append(item)              # 新标识 → 追加

    write_json_atomic(path, raw)
    return path


def _items_of(value: Any, *, where: str) -> list[dict]:
    """覆盖层的取值必须是**内联条目数组**（与 ``provides`` 的文件路径数组不同）。"""
    if not isinstance(value, list):
        raise ConfigError(
            f"{where} 必须是数组（内联条目；覆盖层不指向文件）：{value!r}")
    out: list[dict] = []
    for i, item in enumerate(value):
        if not isinstance(item, dict):
            raise ConfigError(f"{where}[{i}] 必须是对象：{item!r}")
        out.append(item)
    return out


__all__ = ["FILENAME", "overlay_path", "parse_overlay", "load_overlay",
           "upsert_overlay"]
