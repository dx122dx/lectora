# -*- coding: utf-8 -*-
"""pipeline 装配、执行、延迟加载。

- ``build_steps``：pipeline 定义 → [(Module, params), ...]；校验类型链
- ``run_steps``：顺序执行；逐步日志；临时目录清理
- ``load_pipeline_def``：从 ``data/lock/*.json`` 读取占位符 pipeline
- ``run_subpipeline``：placeholder runner 调用的入口

placeholder 文件位置：``data/lock/pipeline-{hash}.json``；
章节 front matter 的 ``pipeline`` 字段存**相对 data/ 的路径**，如
``lock/pipeline-abc123.json``。

pipeline 概念文件允许两种形态（写者用 ``write_pipeline_file``、
读者一律 ``load_pipeline_file``）：

- ``[ ...steps... ]``：无凭证的老形态；
- ``{"steps": [...], "token": "<prefix>/<data>"}``：携带该 pipeline 自己的
  persistent token —— 由写者在**自己持有**的 token 上派生最小权限后存进来
  （占位符 pipeline 是延迟执行的，届时签发者已不在场）。
"""
from __future__ import annotations
from ..core.session import Session

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import (TYPE_CHECKING, Any, Callable, Iterable, NotRequired,
                    Optional, TypedDict, cast)

from ..content.vfs import VFS
from ..core import types as B
from ..core.console import (Progress, ProgressSink, default_sink, get_logger,
                            stage)


class PipelineFileRaw(TypedDict, total=False):
    """pipeline 概念文件（裸 JSON）的形态。

    与 dataclass ``PipelineFile`` 并行：本类用于 ``load_pipeline_file`` 读取 /
    ``write_pipeline_file`` 写出的**裸 JSON**，``steps`` 项即
    :class:`~src.core.config.PipelineStepDef`。
    """
    steps: list[Any]
    token: str
from ..core.http import default_http
from ..core.identifier import BUILTIN_NAMESPACE
from ..core.log_scope import tag_scope
from ..core.pathjail import PathJail, make_jail
from ..core.retry import RetryPolicy
from ..core.retry import resolve as retry_resolve
from ..core.types import Bundle, Chapter
from ..module.context import ModuleContext, PluginContext
from ..module.module import Module
from ..module.pipeline import link_modules, normalize_pipeline, parse_pipeline
from ..module.registry import get_module
from ..security import TokenLike, TokenStr
from .overrides import (DEFAULT_DIRNAME, apply_pipeline_rules, load_rules,
                        pipeline_names)

if TYPE_CHECKING:
    from ..plugin.registry import PluginRegistry

_log = get_logger("pipeline.steps")


# --------------------------------------------------------------------------- #
# 装配
# --------------------------------------------------------------------------- #

def build_steps(pipeline_def: list[Any], *,
                registry: "PluginRegistry | None" = None
                ) -> list[tuple[Module, dict]]:
    steps: list[tuple[Module, dict]] = []
    for name, params in parse_pipeline(pipeline_def):
        steps.append((get_module(name, registry=registry), params))
    link_modules([m for m, _ in steps])
    return steps


# --------------------------------------------------------------------------- #
# 执行
# --------------------------------------------------------------------------- #

def _dispose_prev(prev: Optional[Bundle], cur: Optional[Bundle]) -> None:
    """pipeline 上一步产出的 Bundle 若携带临时目录，且已被新 Bundle 取代，
    则清理掉。仅当 ``prev is not cur``（模块确实产出了新 Bundle）时。
    """
    if prev is None or prev is cur:
        return
    data = getattr(prev, "data", None)
    if not isinstance(data, (Path, PathJail)):
        return
    try:
        if data.is_dir():
            _log.debug("dispose temp dir: %s", data)
        prev.cleanup()
    except Exception as e:
        _log.debug("dispose 失败（忽略）: %s", e)


def _restrict_directories(bundle: Optional[Bundle]) -> Optional[Bundle]:
    """插件步骤前把目录载荷换成受限对象。

    就地替换：插件若原样传回同一 Bundle，``prev is cur`` 仍成立，目录不会被
    误当作"已被取代"而回收。
    """
    if bundle is None:
        return None
    if (bundle.meta or {}).get("kind") != B.BUILTIN_DIRECTORIES:
        return bundle
    data = bundle.data
    if isinstance(data, (str, Path)):
        bundle.data = make_jail(data)
    return bundle


def _source_tag(ctx: ModuleContext) -> str:
    """执行域身份 → 日志标签；身份不全 → 空串（= 不加层）。

    命名空间为空按 ``builtin`` 算，与 ``ModuleContext`` 解析 constants
    路径的口径一致。
    """
    name = (ctx.source_name or "").strip()
    if not name:
        return ""
    ns = (ctx.source_ns or BUILTIN_NAMESPACE).strip() or BUILTIN_NAMESPACE
    return f"{ns}:{name}"


def run_steps(steps: list[tuple[Module, dict]], ctx: ModuleContext,
              initial: Optional[Bundle] = None, *,
              cancel: Optional[Callable[[], None]] = None
              ) -> Optional[Bundle]:
    """顺序执行 pipeline；全程挂在该执行域的日志作用域里。

    因此模块内部（含内置与插件）的每条日志都带 ``[ns:name]`` 前缀 ——
    多源并行更新时不必靠时间猜日志出自哪个源。

    ``cancel``：每个步骤开始前的协作检查点（通常传 ``Task.check_cancel``）。
    """
    with tag_scope(_source_tag(ctx)):
        return _run_steps(steps, ctx, initial=initial, cancel=cancel)


def _run_steps(steps: list[tuple[Module, dict]], ctx: ModuleContext,
               initial: Optional[Bundle] = None, *,
               cancel: Optional[Callable[[], None]] = None
               ) -> Optional[Bundle]:
    bundle: Optional[Bundle] = initial
    n = len(steps)

    # 外层 = 步骤 i/N（主轨，最下）；各模块自己的进度经步骤 sink 落到上一层。
    with stage(ctx.progress, "总进度", total=n) as run:
        for i, (module, params) in enumerate(steps, 1):
            if cancel is not None:
                cancel()                 # 协作式取消：步骤边界检查
            errs = module.manifest.validate_params(params)
            if errs:
                raise ValueError(
                    f"{module.manifest.qualified_name}: " + "; ".join(errs))

            _log.debug("step %d/%d → %s params=%s",
                       i, n, module.manifest.qualified_name, params)

            ctx.retry = retry_resolve(module.manifest.retry,
                                      params.get("retry"))
            ctx.params = params
            run.update(done=i - 1, current=module.manifest.name)

            # 本步骤的进度落到 depth+1：模块仍按老方式上报 Progress，由
            # ScopedSink 抬层；步骤结束收掉这一层，不影响主轨。
            step_sink = run.sub_sink()
            saved_progress = ctx.progress
            ctx.progress = step_sink
            # 插件模块只拿收窄视图（core 层对象不下发）；内置模块用完整 ctx。
            # cast：PluginContext 是 ModuleContext 的子集门面，运行期由它自己
            # 拦越界属性（见 src/module/context.py）。
            step_ctx = (ctx if module.manifest.namespace == BUILTIN_NAMESPACE
                        else cast(ModuleContext, PluginContext(ctx)))

            prev = bundle
            step_bundle = (bundle if module.manifest.namespace == BUILTIN_NAMESPACE
                           else _restrict_directories(bundle))
            try:
                result = module.run(step_bundle, step_ctx)

                if isinstance(result, list):
                    raise NotImplementedError(
                        "BundleGroup / DAG 尚未实现；"
                        "run 应返回单个 Bundle 或 None")

                bundle = result
                _dispose_prev(prev, bundle)

                out_kind = module.manifest.output_kind()
                if out_kind and bundle is not None:
                    verrs = B.validate(bundle, out_kind)
                    if verrs:
                        raise ValueError(
                            f"{module.manifest.qualified_name} 输出 "
                            f"{out_kind} 校验失败: " + "; ".join(verrs))
            except BaseException:
                # 失败 / Ctrl-C：当前 bundle 的临时目录（mkdtemp）必须就地
                # 回收，否则管线不会再有"下一位"来 dispose 它。
                if isinstance(bundle, Bundle):
                    bundle.cleanup()
                raise
            finally:
                ctx.progress = saved_progress
                step_sink(Progress(phase="done"))

            run.advance(1)
            _log.debug("step %d/%d done → kind=%s",
                       i, n, (bundle.meta.get("kind") if bundle else None))

    return bundle


# --------------------------------------------------------------------------- #
# 延迟加载
# --------------------------------------------------------------------------- #

def _merge_pipeline_params(pipeline_def: list[Any], patch: Any) -> None:
    if not isinstance(patch, dict):
        return
    for idx_key, fields in patch.items():
        try:
            i = int(idx_key)
        except (TypeError, ValueError):
            continue
        if i < 0 or i >= len(pipeline_def):
            continue
        if not isinstance(fields, dict):
            continue
        item = pipeline_def[i]
        if isinstance(item, str):
            pipeline_def[i] = {"module": item, "params": dict(fields)}
        elif isinstance(item, dict):
            params = item.setdefault("params", {})
            if isinstance(params, dict):
                params.update(fields)


@dataclass
class PipelineFile:
    """占位符 pipeline 文件的内容：步骤 + 它自己的 token（可空）。"""
    steps: list = field(default_factory=list)
    token: Optional[TokenLike] = None


def _load_raw(ph_file: Path) -> Any:
    try:
        return json.loads(ph_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        raise ValueError(f"pipeline 读取失败: {e}") from e


def _overrides_dir(data_dir: Path) -> Path:
    """覆盖目录：``config.snapshot.overrides``；无环境退回默认位置。"""
    ctx = Session.maybe_current()
    if ctx is None:
        return Path(data_dir) / DEFAULT_DIRNAME
    return Path(ctx.config.snapshot.overrides)


def _pipeline_name(rel: str) -> str:
    """``lock/pipeline-<hash>.json`` → ``<hash>``；非该形态时取文件名主干。"""
    stem = Path(rel).name
    if stem.endswith(".json"):
        stem = stem[: -len(".json")]
    if stem.startswith("pipeline-"):
        stem = stem[len("pipeline-"):]
    return stem


def load_pipeline_file(chapter: Chapter, data_dir: Path) -> PipelineFile:
    """读占位符 pipeline 文件，返回 ``PipelineFile(steps, token)``。

    步骤读入后立即 ``normalize_pipeline``（str 项 → dict）。
    """
    rel = str(chapter.meta.get("pipeline") or "").strip()
    if not rel or ".." in rel or rel.startswith("/") or "\\" in rel:
        raise ValueError(f"pipeline 路径不合法: {rel!r}")

    data_root = Path(data_dir).resolve()
    ph_file = (data_root / rel).resolve()
    # ``str.startswith`` 会让 ``<data_dir>-backup`` 这类同名前缀的兄弟目录
    # 通过校验，这里用路径包含语义。
    if not ph_file.is_relative_to(data_root):
        raise ValueError(f"pipeline 路径越界: {rel!r}")
    if not ph_file.is_file():
        raise FileNotFoundError(f"pipeline 文件不存在: {ph_file}")

    raw = _load_raw(ph_file)

    token: Optional[TokenLike] = None
    if isinstance(raw, dict):
        # 文本边界（JSON 里的裸串）→ TokenStr.of（非法按"无凭证"）
        token = TokenStr.of(raw.get("token"))
        raw = raw.get("steps")
        if raw is None:
            raw = raw.get("pipeline") if isinstance(raw, dict) else None
    if not isinstance(raw, list) or not raw:
        raise ValueError("pipeline 定义必须是非空数组")

    pipeline_def = normalize_pipeline(raw)

    patch = chapter.meta.get("pipeline_params")
    if patch is not None:
        _merge_pipeline_params(pipeline_def, patch)

    # 覆盖表（category=pipeline）：叠加在写盘值与章节 patch 之上
    rules = load_rules(_overrides_dir(data_root))
    if rules:
        pipeline_def = apply_pipeline_rules(
            pipeline_def, rules,
            pipeline_name=_pipeline_name(rel),
            all_names=pipeline_names(data_root / "lock"))

    _log.debug("load_pipeline_file rel=%s steps=%d token=%s patch=%s",
               rel, len(pipeline_def), bool(token), patch)
    return PipelineFile(steps=pipeline_def, token=token)


def load_pipeline_def(chapter: Chapter, data_dir: Path) -> list:
    """``load_pipeline_file(...).steps``（不带 token 的便捷入口）。"""
    return load_pipeline_file(chapter, data_dir).steps


def write_pipeline_file(path: Path, steps: list,
                        token: Optional[TokenLike] = None
                        ) -> Optional[TokenLike]:
    """落盘占位符 pipeline；带 token 时写成 ``{"steps","token"}``。

    返回实际写入的 token（``None`` = 没派生凭证，保持老形态）；
    出界（写 JSON）时统一 ``str(token)``。
    """
    payload: Any = list(steps)
    if token:
        payload = {"steps": list(steps), "token": str(token)}
    # 原子写：半写的 pipeline 文件会让 load_pipeline_file 直接报错
    from ..core.config import write_json_atomic
    write_json_atomic(path, payload)
    return token


def required_uri_permissions(steps: list[tuple[Any, dict]], ns: str = "",
                             name: str = "") -> tuple[str, ...]:
    """pipeline 里所有模块声明的 URI 权限（通配符模式）并集（去重保序）。"""
    out: list[str] = []
    for module, _params in steps or []:
        for p in module.manifest.resolve_uri_permissions(ns, name):
            if p not in out:
                out.append(p)
    return tuple(out)


def derive_pipeline_token(parent: Optional[TokenLike],
                          permissions: Iterable[str], *,
                          zone: str, note: str = "") -> Optional[TokenLike]:
    """由调用方 token 派生 pipeline 专用 persistent token（最小权限）。

    - 先用 ``granted_subset`` 把目标权限收敛到父 token 已授权的范围
      （越界项只告警，不抬高权限）；
    - 父 token 未携带 / 无可授权项 → ``None``（调用方按"无凭证"处理）；
    - 返回值交给 ``write_pipeline_file``，出界时才 ``str(token)``。
    """
    wanted = tuple(p for p in (permissions or []) if p)
    if parent is None or not wanted:
        return None

    from ..security import TokenKind
    sec = Session.current().security
    grants = sec.granted_subset(parent, wanted)
    skipped = [p for p in wanted if p not in grants]
    if skipped:
        _log.warning("pipeline token 派生跳过未授权权限：%s", skipped)
    if not grants:
        _log.warning("父 token 未授权任何所需权限，pipeline 不携带 token")
        return None
    tok = sec.derive(parent, grants, kind=TokenKind.PERSISTENT,
                     prefix=zone, note=note)
    _log.debug("pipeline token zone=%s grants=%d", zone, len(grants))
    return tok


def run_subpipeline(pipeline_def: list[Any], work_dir: str,
                    vfs: VFS,
                    sink: Optional[ProgressSink] = None,
                    lock_dir: Optional[Path] = None,
                    registry: "PluginRegistry | None" = None,
                    token: Optional[TokenLike] = None,
                    cancel: Optional[Callable[[], None]] = None,
                    temp_dir: Optional[Path] = None) -> None:
    if not isinstance(pipeline_def, list) or not pipeline_def:
        raise ValueError("pipeline_def 必须是非空数组")
    steps = build_steps(pipeline_def, registry=registry)
    _log.debug("run_subpipeline work_dir=%r steps=%d",
               work_dir, len(steps))

    if sink is None:
        sink = default_sink(f"加载 {work_dir}")

    # token 是**这条 pipeline 自己的凭证**：写方在概念文件里派生好存进来
    # （见 derive_pipeline_token）—— 延迟执行时签发者已不在场。
    ctx = ModuleContext(
        vfs=vfs, http=default_http(),
        progress=sink, retry=RetryPolicy(), log=_log,
        spec={}, params={},
        work_dir=work_dir,
        lock_dir=lock_dir,
        temp_dir=temp_dir,
        access_token=token,
    )
    initial = Bundle(meta={"kind": B.BUILTIN_UPDATE_REQUEST})
    try:
        run_steps(steps, ctx, initial=initial, cancel=cancel)
    finally:
        sink(Progress(phase="done", message=""))


__all__ = [
    "PipelineFile",
    "build_steps", "run_steps",
    "load_pipeline_file", "load_pipeline_def", "write_pipeline_file",
    "required_uri_permissions", "derive_pipeline_token",
    "run_subpipeline",
]