# -*- coding: utf-8 -*-
"""pipeline 的会话级状态：覆盖表、占位符 pipeline 名与告警去重的宿主。

缓存与去重集合随会话走：失效入口是 ``session.reload()``，换一份覆盖表
或重载配置都不会留下旧值。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING, Optional

from lectora.components.config import ConfigError
from lectora.components.content.library import LibraryComponent
from lectora.components.resource.types import CollectedItem, ExportTarget
from lectora.typecheck import FreeDict
from lectora.components.paths.component import PathsComponent
from lectora.core.session import SessionBound, marks
from lectora.utils.json import read_text_smart
from . import naming
from .overrides import CATEGORIES, OverrideError, Rule, log_warning, parse_rule

if TYPE_CHECKING:
    from lectora.core.session import Session

_FILE_GLOB = "*.json"
_PIPELINE_PREFIX = "pipeline-"
_PIPELINE_GLOB = "pipeline-*.json"


def _dir_signature(d: Path, *, pattern: str = _FILE_GLOB
                   ) -> tuple[tuple[str, int, int], ...]:
    """目录内容签名：``(文件名, mtime_ns, size)``；不读文件内容。"""
    if not d.is_dir():
        return ()
    out: list[tuple[str, int, int]] = []
    for p in sorted(d.glob(pattern)):
        try:
            st = p.stat()
        except OSError:
            continue
        if p.is_file():
            out.append((p.name, st.st_mtime_ns, st.st_size))
    return tuple(out)


def _load_file(path: Path) -> list[Rule]:
    try:
        text = read_text_smart(path.name, path.read_bytes())
    except (OSError, ValueError) as e:
        raise ConfigError(f"覆盖表读取失败：{e}", path=path) from e
    try:
        raw = json.loads(text)
    except json.JSONDecodeError as e:
        raise ConfigError(
            f"覆盖表不是合法 JSON：{e.msg}（第 {e.lineno} 行第 {e.colno} 列）",
            path=path) from e
    if not isinstance(raw, list):
        raise ConfigError(
            f"覆盖表顶层必须是数组，实际是 {type(raw).__name__}", path=path)
    rules: list[Rule] = []
    for i, item in enumerate(raw):
        try:
            rule = parse_rule(item, where=f"{path.name}[{i}]")
        except OverrideError as e:
            raise ConfigError(str(e), path=path) from e
        if not rule.selector.categories:
            raise ConfigError(
                f"{path.name}[{i}]：规则缺少 category："
                f"{' / '.join(CATEGORIES)} 之一", path=path)
        rules.append(rule)
    return rules


class Pipeline(SessionBound):
    """覆盖表与占位符 pipeline 名的缓存宿主（``session.get[PipelineComponent]()`` 的值）。

    缓存键是目录内容签名（文件名 + mtime + size）：文件变了签名就变，
    读盘自动重做，不用显式失效。``reload()`` 供会话重载时整体丢弃。
    """

    def __init__(self, overrides_dir: Path | str, lock_dir: Path | str) -> None:
        self.overrides_dir: Path = Path(overrides_dir)
        self.lock_dir: Path = Path(lock_dir)
        self._rules: Optional[list[Rule]] = None
        self._rules_sig: Optional[tuple[tuple[str, int, int], ...]] = None
        self._names: Optional[tuple[str, ...]] = None
        self._names_sig: Optional[tuple[tuple[str, int, int], ...]] = None
        self._warned: set[tuple[str, str, str]] = set()

    def rules(self) -> list[Rule]:
        """读覆盖目录下全部 ``*.json``（名字字典序）合并成一张规则表。

        目录不存在 → 空表；文件语法错 → ``ConfigError``（fail-fast）。
        """
        sig = _dir_signature(self.overrides_dir)
        if self._rules is not None and self._rules_sig == sig:
            return list(self._rules)
        rules: list[Rule] = []
        if self.overrides_dir.is_dir():
            for p in sorted(self.overrides_dir.glob(_FILE_GLOB)):
                if p.is_file():
                    rules.extend(_load_file(p))
        self._rules = rules
        self._rules_sig = sig
        return list(rules)

    def names(self) -> tuple[str, ...]:
        """``lock`` 目录下全部占位符 pipeline 名（``pipeline-<hash>.json`` 的 hash）。

        作为 ``pipeline`` 类别规则的「目标全集」（判定未命中）。
        """
        sig = _dir_signature(self.lock_dir, pattern=_PIPELINE_GLOB)
        if self._names is not None and self._names_sig == sig:
            return self._names
        names: list[str] = []
        for p in sorted(self.lock_dir.glob(_PIPELINE_GLOB)):
            stem = p.name[len(_PIPELINE_PREFIX):-len(".json")]
            if stem:
                names.append(stem)
        self._names = tuple(names)
        self._names_sig = sig
        return self._names

    def warn(self, rule: Rule, reason: str) -> None:
        """记一条「规则未生效」；同一条规则同一原因只报一次。

        占位符会反复执行同一 pipeline，不去重的话日志会被刷屏。
        """
        key = (rule.origin, rule.text, reason)
        if key in self._warned:
            return
        self._warned.add(key)
        log_warning(rule, reason)

    def auto_name(self, targets: list[ExportTarget],
                  mds: list[CollectedItem]) -> str:
        """根据导出目标自动生成输出文件名（不含扩展名）。

        目录链来自本会话的内容库，因此归属这里而不是散在命名工具里。
        """
        lib = self.session.get[LibraryComponent]()
        dir_t = [t for t in targets if t.get("kind") == "dir"]
        md_t = [t for t in targets if t.get("kind") == "md"]

        if len(dir_t) == 1 and not md_t:
            return naming.dir_name(lib, str(dir_t[0].get("path", "")))

        if not dir_t and len(mds) == 1:
            c = lib.get_md(mds[0]["path"])
            dir_display = naming.dir_name(lib, mds[0]["path"])
            return f"{dir_display}_{c['title']}" if c else dir_display

        if not dir_t and len(mds) > 1:
            dir_display = naming.dir_name(lib, mds[0]["path"])
            names = [m["path"].rsplit("/", 1)[-1] for m in mds]
            if all(n.isdigit() for n in names):
                return (f"{dir_display}_第{min(int(n) for n in names)}"
                        f"-{max(int(n) for n in names)}章")
            return f"{dir_display}_选集"

        chains = [lib.dir_chain(m["path"]) for m in mds]
        common = naming.join_chains(chains)
        sub = common[1:] if len(common) > 1 else common
        if sub:
            return naming.chain_label(sub, " ") + "_选集"
        return (chains[0][0].get("title", "") if chains and chains[0] else "") \
            + "_选集"

    def reload(self) -> None:
        """清空缓存与告警去重（会话重载时调用）。"""
        self._rules = None
        self._rules_sig = None
        self._names = None
        self._names_sig = None
        self._warned.clear()


@marks.component("pipeline")
@marks.dependencies(PathsComponent)
class PipelineComponent(marks.Component[Pipeline]):
    """``session.get[PipelineComponent]()``：覆盖表与占位符 pipeline 名的缓存宿主。"""

    def __init__(self, session: "Session", params: FreeDict,
                 *, token: object = None) -> None:
        paths = session.get[PathsComponent]()
        self.value: Pipeline = Pipeline(paths.overrides_dir, paths.lock_dir)


__all__ = ["Pipeline", "PipelineComponent"]
