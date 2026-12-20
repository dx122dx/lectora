#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""通用 agent 启动器：``--agent:<文件>[=<参数>]`` 先于主程序挂载组件。

用法::

    python agent.py --agent:tools/debug_repl.py=repl1 browse
    python agent.py --agent:a.py --agent:b.py=foo browse

``--agent:`` 之后到**首个** ``=`` 为文件路径，``=`` 之后是**原始字符串**
参数（不分割、不解析；缺省为空串）。其余 token 原样交给 ``lectora.cli.main``。

agent 模块可提供两个可选函数，缺失视为 no-op::

    def premain(args: str) -> None: ...     # 同步，按命令行顺序
    def agentmain(args: str) -> None: ...   # 各自 daemon 线程，按同序启动

``premain`` 抛异常 → 打印堆栈、跳过该 agent（其 ``agentmain`` 也不再执行），
其余 agent 与主程序照常启动。首个裸 ``--`` 之后的 token 不扫描，与
``lectora/cli/_reserved.py`` 的终止符语义一致。

每个加载的 agent 模块在顶层代码执行前注入全局 ``agentsShared``（进程内唯一的
``SimpleNamespace``），供不同 agent 交换对象；工具私有条目放进各自的子命名空间，
公共层只放通用约定。
"""
from __future__ import annotations

import importlib.util
import sys
import threading
import traceback
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Optional, Sequence

ROOT = Path(__file__).resolve().parent      # 本文件就放在仓库根

_PREFIX = "--agent:"
_TERMINATOR = "--"

#: 进程内所有 agent 共用的交换空间；各 agent 的私有条目放进各自的子命名空间。
agentsShared: SimpleNamespace = SimpleNamespace()


@dataclass(frozen=True)
class _Spec:
    """一个 ``--agent:`` 参数：文件路径 + 原始参数字符串。"""

    path: str
    args: str


def _warn(message: str) -> None:
    print(f"[agent] {message}", file=sys.stderr)


# --------------------------------------------------------------------------- #
# 参数解析
# --------------------------------------------------------------------------- #

def split_agents(argv: Sequence[str]) -> tuple[list[_Spec], list[str]]:
    """拆出 agent 声明与剩余参数。

    只扫首个裸 ``--`` 之前的 token（那里是 ``scripts run`` 的尾段，逐字保留）；
    分隔符本身留在返回的剩余参数里，让 argparse 的 ``--`` 语义继续生效。
    """
    items = list(argv)
    stop = items.index(_TERMINATOR) if _TERMINATOR in items else len(items)
    specs: list[_Spec] = []
    rest: list[str] = []
    for token in items[:stop]:
        if token.startswith(_PREFIX):
            path, _, args = token[len(_PREFIX):].partition("=")
            specs.append(_Spec(path.strip(), args))
        else:
            rest.append(token)
    rest.extend(items[stop:])
    return specs, rest


def _resolve(path: str) -> Optional[Path]:
    """按当前工作目录定位 agent 文件；绝对路径原样使用，不存在返回 ``None``。

    与 ``python script.py`` 的约定一致：命令行给的文件路径以 cwd 为准，不回退
    到仓库根——否则同一个参数换个目录就可能指向另一个同名文件。
    """
    if not path:
        return None
    target = Path(path).expanduser()
    if not target.is_absolute():
        target = Path.cwd() / target
    return target.resolve() if target.is_file() else None


# --------------------------------------------------------------------------- #
# 加载与调用
# --------------------------------------------------------------------------- #

def _load(spec: _Spec, index: int) -> Optional[ModuleType]:
    """按文件路径加载 agent 模块；失败只警告，不阻断启动。"""
    resolved = _resolve(spec.path)
    if resolved is None:
        _warn(f"跳过 agent（文件不存在）：{spec.path}")
        return None
    name = f"_debug_agent_{index}_{resolved.stem}"
    try:
        loader = importlib.util.spec_from_file_location(name, resolved)
        if loader is None or loader.loader is None:
            _warn(f"跳过 agent（无法作为模块加载）：{spec.path}")
            return None
        module = importlib.util.module_from_spec(loader)
        sys.modules[name] = module        # dataclass / 自引用要求先登记
        setattr(module, "agentsShared", agentsShared)  # 顶层代码与钩子都按全局名访问
        loader.loader.exec_module(module)
        return module
    except KeyboardInterrupt:
        raise
    except BaseException:                 # noqa: BLE001 —— 单个 agent 失败不阻断
        sys.modules.pop(name, None)
        _warn(f"跳过 agent（导入失败）：{spec.path}")
        traceback.print_exc()
        return None


def call_hook(module: ModuleType, hook: str, args: str) -> bool:
    """调用可选钩子；返回是否继续执行该 agent 的后续步骤。"""
    fn = getattr(module, hook, None)
    if fn is None:
        return True
    try:
        fn(args)
    except KeyboardInterrupt:
        raise
    except BaseException:                 # noqa: BLE001 —— 钩子失败只跳过该 agent
        _warn(f"{module.__name__}.{hook} 失败，已跳过该 agent")
        traceback.print_exc()
        return False
    return True


def _run_agentmain(module: ModuleType, args: str) -> None:
    call_hook(module, "agentmain", args)


# --------------------------------------------------------------------------- #
# 入口
# --------------------------------------------------------------------------- #

def run(argv: Optional[Sequence[str]] = None) -> None:
    src_root = ROOT / "src"
    if str(src_root) not in sys.path:
        sys.path.insert(0, str(src_root))

    specs, rest = split_agents(list(sys.argv[1:] if argv is None else argv))

    ready: list[tuple[ModuleType, str]] = []
    for index, spec in enumerate(specs, 1):
        module = _load(spec, index)
        if module is not None and call_hook(module, "premain", spec.args):
            ready.append((module, spec.args))

    for module, args in ready:
        threading.Thread(target=_run_agentmain, args=(module, args),
                         name=f"agentmain:{module.__name__}",
                         daemon=True).start()

    from lectora.cli import main
    main(rest)


if __name__ == "__main__":
    run()
