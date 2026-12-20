# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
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
from lectora.core.session import Session

import json
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import (TYPE_CHECKING, Any, Callable, Iterable, NotRequired,
                    Optional, TypedDict, cast)

from lectora.components.config.contracts import PipelineStepRaw
from lectora.components.content.vfs import VFS
from lectora.typecheck import FreeDict, check_out
from lectora.utils.console import (Progress, ProgressSink, default_sink, get_logger,
                            stage, warn_once)


class PipelineFileRaw(TypedDict, total=False):
    """pipeline 概念文件（裸 JSON）的形态。

    与 dataclass ``PipelineFile`` 并行：本类用于 ``load_pipeline_file`` 读取 /
    ``write_pipeline_file`` 写出的**裸 JSON**，``steps`` 项即
    :class:`~lectora.components.config.contracts.PipelineStepDef`。
    """
    steps: list[Any]
    token: str
from lectora.utils.http import default_http
from lectora.utils.identifier import BUILTIN_NAMESPACE
from lectora.utils.log_scope import tag_scope
from lectora.components.paths import lock_dir
from lectora.components.content.model import Chapter
from lectora.components.module import bundle as B
from lectora.components.module.bundle import Bundle, BundleGroup
from lectora.components.module.context import ModuleContext, PluginContext
from lectora.components.module.module import Module
from lectora.components.module.pipeline import link_modules, normalize_pipeline, parse_pipeline
from lectora.components.module.policy import (ParallelPolicy, RetryPolicy, parallel_resolve,
                             retry_resolve)
from lectora.components.module.registry import ModuleRegistry
from lectora.components.security import TokenLike, TokenStr
from .executor import pmap
from .overrides import DEFAULT_DIRNAME, apply_pipeline_rules
from .state import Pipeline

if TYPE_CHECKING:  # 仅类型：签名注解，运行期由调用方传入实例
    from lectora.components.resource.uri import UriRegistry

_log = get_logger("pipeline.steps")


# --------------------------------------------------------------------------- #
# 装配
# --------------------------------------------------------------------------- #

def build_steps(pipeline_def: list[PipelineStepRaw], *,
                modules: Optional[ModuleRegistry] = None
                ) -> list[tuple[Module, FreeDict]]:
    """把 pipeline 定义装配成 ``(模块, 参数)`` 序列。"""
    registry = modules or ModuleRegistry()
    steps: list[tuple[Module, FreeDict]] = []
    for name, params in parse_pipeline(pipeline_def):
        steps.append((registry.get(name), params))
    link_modules([m for m, _ in steps])
    return steps


# --------------------------------------------------------------------------- #
# 执行
# --------------------------------------------------------------------------- #

def _bundles(value: Any) -> list[Bundle]:
    """取出值里的全部 Bundle；形状非法（裸 list / 其它类型）当场报错。

    ``Bundle.data`` 只装一个实体，复数一律用 :class:`BundleGroup` 表达；
    裸 list 既不是单值也不是组，一律视为误传。
    """
    if value is None:
        return []
    if isinstance(value, Bundle):
        return [value]
    if isinstance(value, BundleGroup):
        items = list(value.items)
        for i, item in enumerate(items):
            if not isinstance(item, Bundle):
                raise TypeError(
                    f"BundleGroup 第 {i} 项不是 Bundle"
                    f"（实际 {type(item).__name__}）")
        return items
    if isinstance(value, list):
        raise TypeError(
            "模块返回了裸 list：复合 Bundle 请用 BundleGroup(items=[...]) 包装")
    raise TypeError(
        f"pipeline 值必须是 Bundle / BundleGroup / None，"
        f"实际 {type(value).__name__}")


def _cleanup_items(bundles: list[Bundle]) -> None:
    for b in bundles:
        try:
            b.cleanup()
        except Exception as e:                  # noqa: BLE001 —— 回收尽力而为
            _log.debug("cleanup 失败（忽略）: %s", e)


def _cleanup(value: Any) -> None:
    """回收值里各 Bundle 的临时目录（失败 / 中断时就地收尾）。"""
    try:
        _cleanup_items(_bundles(value))
    except TypeError:
        pass


def _dispose_prev(prev: Any, cur: Any) -> None:
    """上一步的产出若已被新值取代（不是同一个对象），回收其临时目录。"""
    if prev is None:
        return
    try:
        olds = _bundles(prev)
        keep = {id(b) for b in _bundles(cur)}
    except TypeError:
        return
    for b in olds:
        if id(b) in keep:
            continue
        data = getattr(b, "data", None)
        if not isinstance(data, Path):
            continue
        try:
            if data.is_dir():
                _log.debug("dispose temp dir: %s", data)
            b.cleanup()
        except Exception as e:                  # noqa: BLE001 —— 回收尽力而为
            _log.debug("dispose 失败（忽略）: %s", e)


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


def _result_bundles(module: Module, result: Any) -> list[Bundle]:
    """单次调用的结果 → Bundle 列表（None = 该分支不产出）。"""
    if result is None:
        return []
    if isinstance(result, Bundle):
        return [result]
    if isinstance(result, BundleGroup):
        return _bundles(result)
    hint = ("返回了裸 list：复合 Bundle 请用 BundleGroup(items=[...]) 包装"
            if isinstance(result, list) else
            f"返回值非法：{type(result).__name__}"
            f"（应为 Bundle / BundleGroup / None）")
    raise TypeError(f"{module.manifest.qualified_name} {hint}")


def _accept_result(module: Module,
                   result: Any) -> Bundle | BundleGroup | None:
    """单值 / raw 整组调用的返回值：只校验形状，不拆组。"""
    _result_bundles(module, result)
    return cast(Bundle | BundleGroup | None, result)


def _validate_output(module: Module, value: Any) -> None:
    """按本步声明的输出 kind 逐元素校验（组内每个 Bundle 都要过）。"""
    out_kind = module.manifest.output_kind()
    if not out_kind:
        return
    for b in _bundles(value):
        verrs = B.validate(b, out_kind)
        if verrs:
            raise ValueError(
                f"{module.manifest.qualified_name} 输出 {out_kind} 校验失败: "
                + "; ".join(verrs))


def _kind_of(value: Any) -> Any:
    """日志用的形状描述：组给出元素数与 kind，单值取自己的 kind。"""
    if isinstance(value, BundleGroup):
        kind = (value.meta or {}).get("kind")
        if not kind and value.items:
            kind = (value.items[0].meta or {}).get("kind")
        return f"BundleGroup({len(value.items)}, {kind or '无 kind'})"
    if isinstance(value, Bundle):
        return (value.meta or {}).get("kind")
    return None


class _BranchSink:
    """分支进度：同一子轨里用 ``current`` 标出这条进度来自哪个分支。"""

    def __init__(self, sink: ProgressSink, label: str) -> None:
        self.target: ProgressSink = getattr(sink, "target", sink)
        self.depth: int = int(getattr(sink, "depth", 0) or 0)
        self._label: str = str(label)

    def __call__(self, p: Any) -> None:
        if not isinstance(p, Progress):
            self.target(p)
            return
        current = (f"{p.current} {self._label}".strip() if p.current
                   else self._label)
        self.target(replace(p, depth=self.depth + int(p.depth or 0),
                            current=current))


def _module_ctx(step_ctx: ModuleContext, module: Module) -> ModuleContext:
    """插件模块只拿收窄视图（core 层对象不下发）；内置模块用完整 ctx。

    cast：``PluginContext`` 是 ``ModuleContext`` 的子集门面，运行期由它自己
    拦越界属性（见 ``module/context.py``）。
    """
    if module.manifest.namespace == BUILTIN_NAMESPACE:
        return step_ctx
    return cast(ModuleContext, PluginContext(step_ctx))


def _branch_ctx(step_ctx: ModuleContext, module: Module,
                label: str) -> ModuleContext:
    """分派分支的执行上下文：派生副本 + 标识分支的进度。

    ``replace`` 走 ``__post_init__``，惰性缓存（``reader`` / ``constants``）
    自然重建，不会跨线程共享。
    """
    sub = replace(step_ctx, progress=_BranchSink(step_ctx.progress, label))
    return _module_ctx(sub, module)


def _dispatch_group(module: Module, group: BundleGroup, step_ctx: ModuleContext,
                    policy: ParallelPolicy, jobs: int) -> BundleGroup:
    """组按策略展开：每个元素各调一次 ``run``，结果按原始顺序归位。"""
    items = list(group.items)
    out: list[Bundle] = []

    if policy.is_parallel():
        workers = policy.worker_cap(jobs) or len(items)
        pairs = list(enumerate(items, 1))
        results = pmap(
            pairs,
            lambda pair: module.run(
                pair[1], _branch_ctx(step_ctx, module, f"#{pair[0]}")),
            workers, name=f"{module.manifest.id}-branch")
        try:
            for res in results:
                if isinstance(res, BaseException):
                    continue
                out.extend(_result_bundles(module, res))
        except BaseException:
            _cleanup_items(out)
            raise
        errors = [r for r in results if isinstance(r, BaseException)]
        if errors:
            _cleanup_items(out)
            raise errors[0]
    else:
        for label, bundle in enumerate(items, 1):
            try:
                res = module.run(bundle,
                                 _branch_ctx(step_ctx, module, f"#{label}"))
                out.extend(_result_bundles(module, res))
            except BaseException:
                _cleanup_items(out)
                raise

    if not out:
        # 全部丢弃等于这段工作没有产出：静默返回空组会把「全失败」当成功。
        raise ValueError(
            f"{module.manifest.qualified_name} 分派后组为空：所有分支都没有产出")
    return BundleGroup(items=out)


def _run_step(module: Module, value: Bundle | BundleGroup | None,
              step_ctx: ModuleContext, policy: ParallelPolicy, jobs: int
              ) -> Bundle | BundleGroup | None:
    """执行一步：单值直调；组按本步策略分派。"""
    if isinstance(value, BundleGroup):
        if policy.is_raw():
            return _accept_result(
                module, module.run(value, _module_ctx(step_ctx, module)))
        return _dispatch_group(module, value, step_ctx, policy, jobs)

    return _accept_result(module,
                          module.run(value, _module_ctx(step_ctx, module)))


def _check_terminated(value: Any) -> Bundle:
    """pipeline 必须以 ``builtin:done`` 显式终止：组 / None / 其它 kind 都不算。"""
    if isinstance(value, BundleGroup):
        raise ValueError(
            "pipeline 结束时仍是 BundleGroup：最后一步须自行汇总并返回 "
            f"{B.BUILTIN_DONE}")
    if not isinstance(value, Bundle):
        raise ValueError(
            f"pipeline 未以 {B.BUILTIN_DONE} 终止：末值为 {type(value).__name__}")
    kind = (value.meta or {}).get("kind")
    if kind != B.BUILTIN_DONE:
        raise ValueError(
            f"pipeline 未以 {B.BUILTIN_DONE} 终止：末值为 {kind!r}")
    return value


def run_steps(steps: list[tuple[Module, FreeDict]], ctx: ModuleContext,
              initial: Bundle[Any, Any] | BundleGroup[Any, Any] | None = None, *,
              cancel: Optional[Callable[[], None]] = None,
              jobs: int = 0) -> Bundle:
    """顺序执行 pipeline；全程挂在该执行域的日志作用域里。

    因此模块内部（含内置与插件）的每条日志都带 ``[ns:name]`` 前缀 ——
    多源并行更新时不必靠时间猜日志出自哪个源。

    ``cancel``：每个步骤开始前的协作检查点（通常传 ``Task.check_cancel``）。
    ``jobs``：组内并发的调用方上限（0 = 不限，只受模块策略约束）。
    """
    with tag_scope(_source_tag(ctx)):
        return _run_steps(steps, ctx, initial=initial, cancel=cancel, jobs=jobs)


@dataclass
class StepRun:
    """一次 pipeline 执行的现场：当前值、上一步的值、并发策略与取消检查点。

    执行上下文不在字段里：每步由 :func:`dataclasses.replace` 派生独立 ctx，
    共享 ctx 只读，不再是「改了再还原」的寄存器。
    """

    value: Bundle | BundleGroup | None = None
    prev: Bundle | BundleGroup | None = None
    cancel: Optional[Callable[[], None]] = None
    jobs: int = 0


def _run_steps(steps: list[tuple[Module, FreeDict]], ctx: ModuleContext,
               initial: Bundle[Any, Any] | BundleGroup[Any, Any] | None = None, *,
               cancel: Optional[Callable[[], None]] = None,
               jobs: int = 0) -> Bundle:
    state = StepRun(value=initial, cancel=cancel, jobs=jobs)
    n = len(steps)

    # 外层 = 步骤 i/N（主轨，最下）；各模块自己的进度经步骤 sink 落到上一层。
    with stage(ctx.progress, "总进度", total=n) as run:
        for i, (module, params) in enumerate(steps, 1):
            if state.cancel is not None:
                state.cancel()           # 协作式取消：步骤边界检查
            errs = module.manifest.validate_params(params)
            if errs:
                raise ValueError(
                    f"{module.manifest.qualified_name}: " + "; ".join(errs))

            policy = parallel_resolve(module.manifest.parallel,
                                      params.get("parallel"))
            if policy.is_parallel() and policy.exclusive:
                # 步骤参数可以覆盖策略，装配期校验拦不到这种情况。
                raise ValueError(
                    f"{module.manifest.qualified_name}: "
                    f"parallel.mode='parallel' 与 parallel.exclusive=True 矛盾")

            _log.debug("step %d/%d → %s params=%s",
                       i, n, module.manifest.qualified_name, params)

            run.update(done=i - 1, current=module.manifest.name,
                       force=True)

            # 本步骤的进度落到 depth+1：模块仍按老方式上报 Progress，由
            # ScopedSink 抬层；步骤结束收掉这一层，不影响主轨。
            step_sink = run.sub_sink()
            step_ctx = replace(
                ctx,
                retry=retry_resolve(module.manifest.retry, params.get("retry")),
                params=params,
                progress=step_sink)

            state.prev = state.value
            try:
                state.value = _run_step(module, state.value, step_ctx,
                                        policy, state.jobs)
                _validate_output(module, state.value)
                _dispose_prev(state.prev, state.value)
            except BaseException:
                # 失败 / Ctrl-C：值里的临时目录（mkdtemp）必须就地回收，
                # 否则管线不会再有「下一位」来 dispose 它。
                _cleanup(state.prev)
                if state.value is not state.prev:
                    _cleanup(state.value)
                raise
            finally:
                step_sink(Progress(phase="done"))

            run.advance(1)
            _log.debug("step %d/%d done → kind=%s", i, n,
                       _kind_of(state.value))

    return _check_terminated(state.value)


# --------------------------------------------------------------------------- #
# 延迟加载
# --------------------------------------------------------------------------- #

def _merge_pipeline_params(pipeline_def: list[PipelineStepRaw],
                           patch: FreeDict) -> None:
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
    steps: list[PipelineStepRaw] = field(default_factory=list)
    token: Optional[TokenLike] = None


class PipelineFileDoc(TypedDict):
    """带凭证的占位符 pipeline 文件内容（``{"steps", "token"}``）。"""
    steps: list[PipelineStepRaw]
    token: str


def _load_raw(ph_file: Path) -> Any:
    try:
        return json.loads(ph_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        raise ValueError(f"pipeline 读取失败: {e}") from e


def _pipeline(data_dir: Path) -> Pipeline:
    """覆盖表缓存：有会话用会话那份，否则按 ``data_dir`` 现造一个（不缓存）。"""
    env = Session.maybe_current()
    if env is not None:
        from lectora.components.pipeline.component import PipelineComponent
        return env.get[PipelineComponent]()
    overrides = Path(data_dir) / DEFAULT_DIRNAME
    warn_once(_log, "steps.no-session.overrides",
              "环境缺失：覆盖目录退回 %s", overrides)
    warn_once(_log, "steps.no-session.lock",
              "环境缺失：锁目录退回 %s", lock_dir(data_dir))
    return Pipeline(overrides, lock_dir(data_dir))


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
    pipe = _pipeline(data_root)
    rules = pipe.rules()
    if rules:
        pipeline_def = apply_pipeline_rules(
            pipeline_def, rules,
            pipeline_name=_pipeline_name(rel),
            all_names=pipe.names(), warn=pipe.warn)

    _log.debug("load_pipeline_file rel=%s steps=%d token=%s patch=%s",
               rel, len(pipeline_def), bool(token), patch)
    return PipelineFile(steps=pipeline_def, token=token)


def load_pipeline_def(chapter: Chapter, data_dir: Path
                      ) -> list[PipelineStepRaw]:
    """``load_pipeline_file(...).steps``（不带 token 的便捷入口）。"""
    return load_pipeline_file(chapter, data_dir).steps


def write_pipeline_file(path: Path, steps: list[PipelineStepRaw],
                        token: Optional[TokenLike] = None
                        ) -> Optional[TokenLike]:
    """落盘占位符 pipeline；带 token 时写成 ``{"steps","token"}``。

    返回实际写入的 token（``None`` = 没派生凭证，保持老形态）；
    出界（写 JSON）时统一 ``str(token)``。
    """
    payload: Any = list(steps)
    if token:
        payload = check_out({"steps": list(steps), "token": str(token)},
                            PipelineFileDoc,
                            where=f"pipeline/{path.name}")
    # 原子写：半写的 pipeline 文件会让 load_pipeline_file 直接报错
    from lectora.utils.json import write_json_atomic
    write_json_atomic(path, payload)
    return token


def required_uri_permissions(steps: list[tuple[Module, FreeDict]], ns: str = "",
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
                          note: str = "") -> Optional[TokenLike]:
    """由调用方 token 派生 pipeline 专用 persistent token（最小权限）。

    - 先用 ``granted_subset`` 把目标权限收敛到父 token 已授权的范围
      （越界项只告警，不抬高权限）；
    - 父 token 未携带 / 无可授权项 → ``None``（调用方按"无凭证"处理）；
    - 每条 pipeline 一枚，名字取 manager 生成的随机段（同一父下可重复派生）；
    - 返回值交给 ``write_pipeline_file``，出界时才 ``str(token)``。
    """
    wanted = tuple(p for p in (permissions or []) if p)
    if parent is None or not wanted:
        return None

    from lectora.components.security.component import SecurityComponent
    from lectora.components.security import TokenKind
    sec = Session.current().get[SecurityComponent]()
    grants = sec.granted_subset(parent, wanted)
    skipped = [p for p in wanted if p not in grants]
    if skipped:
        _log.warning("pipeline token 派生跳过未授权权限：%s", skipped)
    if not grants:
        _log.warning("父 token 未授权任何所需权限，pipeline 不携带 token")
        return None
    tok = sec.derive(parent, grants, kind=TokenKind.PERSISTENT,
                     name=None, note=note)
    _log.debug("pipeline token grants=%d note=%s", len(grants), note)
    return tok


def run_subpipeline(pipeline_def: list[PipelineStepRaw], work_dir: str,
                    vfs: VFS,
                    registry: UriRegistry,
                    sink: Optional[ProgressSink] = None,
                    lock_dir: Optional[Path] = None,
                    modules: Optional[ModuleRegistry] = None,
                    token: Optional[TokenLike] = None,
                    cancel: Optional[Callable[[], None]] = None,
                    temp_dir: Optional[Path] = None) -> None:
    if not isinstance(pipeline_def, list) or not pipeline_def:
        raise ValueError("pipeline_def 必须是非空数组")
    steps = build_steps(pipeline_def, modules=modules)
    _log.debug("run_subpipeline work_dir=%r steps=%d",
               work_dir, len(steps))

    if sink is None:
        sink = default_sink(f"加载 {work_dir}")

    # token 是**这条 pipeline 自己的凭证**：写方在概念文件里派生好存进来
    # （见 derive_pipeline_token）—— 延迟执行时签发者已不在场。
    ctx = ModuleContext(
        vfs=vfs, http=default_http(),
        registry=registry,
        progress=sink, retry=RetryPolicy(), log=_log,
        params={},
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