# -*- coding: utf-8 -*-
"""CLI 启动期的**保留参数**统一解析（``-c`` / ``-D`` / ``--config`` / ``--no-plugins``）。

为什么要统一：这四个开关都必须在 argparse **之前**剥离 —— ``-D`` 决定 hook
安装与项目根、``-c`` 决定 AppConfig 怎么装配、``--config`` 决定读哪份配置、
``--no-plugins`` 是应急开关。此前它们分散在三个 ``_extract_*`` 函数与
``cli/_main.py`` 的一处裸循环里，各扫一遍原始 argv，优先级只能靠调用点的
排列顺序表达（先 ``-c`` 后 ``-D``、``--no-plugins`` 最后赋值覆盖）。现在只有
一个入口 :func:`extract_reserved`，优先级在函数体里一眼可见。

终止符 ``--``：首个**裸** ``--``（token 恰好等于 ``"--"``）之后的 token
**一律不再解析**保留参数，而是原样交给消费者 —— ``scripts run`` 的脚本参数
就是靠它躲开 ``-c`` / ``-D`` 的剥离。分隔符**本身保留**在交给 argparse 的
token 流里，让 argparse 自己的 ``--`` 语义（其后按位置参数处理）继续生效，
因此非脚本命令的既有行为完全不变（``main.py list -- X`` 与改造前一致）。

行为细节（逐条保持改造前的语义 —— 统一不等于改语义）：

- ``-D`` 只收 :data:`BOOT_KEYS`，其它键 → 打印错误并 ``sys.exit(2)``；
- ``-c`` **不**剥离引导键（留给 argparse 报未知选项，提示用户改用 ``-D``）；
- ``-c`` 两种形态：``-cKEY=VALUE`` 与 ``-cKEY`` + 下一 token ``.SUB=VALUE``；
- ``--config`` 缺值时把 ``--config`` 留在 token 流里（交给 argparse 报错）；
- ``--no-plugins`` 在**头段**任意位置生效，且**覆盖** ``-cplugin.enabled=true``
  （对应改造前"先建字典、最后再赋值"的优先级）；
- ``-cplugin:<ns>:<key>=<value>``：**本次运行**覆盖该插件的配置（不落盘、不进
  ``plugins config`` 的读写），键支持点分路径、值按标量解析（与 ``plugins config
  set`` 同一份实现）；形态不合法 → 打印用法并 ``sys.exit(2)``。

注意 ``plugin.enabled`` / ``plugin.trusted`` 这类**核心配置键**仍走 ``-c``
（它们是 ``plugin.`` 前缀，不是 ``plugin:`` 前缀），两者不会互相吞。
"""
from __future__ import annotations

import sys
from dataclasses import dataclass, field
from typing import Any, Optional, Sequence

from ..core.console import err_console

#: 引导键：必须早于 src 子模块加载 / 配置装配生效，只能经 ``-D`` 传入
#: （``-c`` 一律按未知键拒绝）。与 ``typecheck.CLI_MODE_KEY``、
#: ``core.config._BOOT_KEYS`` 保持一致（有对齐测试守着）。
BOOT_KEYS = ("root", "data", "type.mode", "type.strict")

_TERMINATOR = "--"
_NO_PLUGINS = "--no-plugins"
_CONFIG = "--config"
_CONFIG_EQ = _CONFIG + "="
#: 插件配置覆盖的键前缀（``-cplugin:<ns>:<key>=<value>``）。
_PLUGIN_OVERRIDE = "-cplugin:"


def _plugin_usage_error(arg: str) -> None:
    err_console.print(
        f"[red]-cplugin: 的形态是 -cplugin:<ns>:<key>=<value>"
        f"（得到 {arg!r}）[/red]")
    sys.exit(2)


@dataclass(frozen=True)
class ReservedArgs:
    """一次保留参数解析的结果。

    - ``overrides``：``-c`` 配置覆盖；``--no-plugins`` 折算成
      ``plugin.enabled=false`` 且覆盖同名的 ``-c``；
    - ``defines``：``-D`` 引导键（只可能是 :data:`BOOT_KEYS` 之一）；
    - ``plugin_settings``：``-cplugin:<ns>:<key>=<value>``（**本次运行**的插件
      配置覆盖，键 → 值；值已按标量解析）；
    - ``config_file``：``--config FILE`` / ``--config=FILE``；
    - ``argv``：交给 argparse 的 token 流 = 剥完保留参数的**头段** +
      ``--`` + 尾段（无分隔符时就是头段）；
    - ``tail``：首个裸 ``--`` 之后的**逐字**尾段（**不含**分隔符本身）。
      ``None`` = 没写分隔符；``[]`` = 写了分隔符但后面为空。
    """

    overrides: dict[str, str] = field(default_factory=dict)
    defines: dict[str, str] = field(default_factory=dict)
    plugin_settings: dict[str, dict[str, Any]] = field(default_factory=dict)
    config_file: Optional[str] = None
    argv: list[str] = field(default_factory=list)
    tail: Optional[list[str]] = None


def split_terminator(
        argv: Sequence[str]) -> tuple[list[str], Optional[list[str]]]:
    """按首个裸 ``--`` 切分：``(头段, 尾段)``；没写分隔符时尾段为 ``None``。

    只认**首个**分隔符：其后出现的 ``--`` 属于尾段内容，原样保留。
    """
    items = list(argv)
    if _TERMINATOR not in items:
        return items, None
    i = items.index(_TERMINATOR)
    return items[:i], items[i + 1:]


def extract_reserved(argv: Sequence[str]) -> ReservedArgs:
    """解析保留参数：**只扫头段**，尾段逐字保留。"""
    head, tail = split_terminator(argv)
    overrides: dict[str, str] = {}
    defines: dict[str, str] = {}
    plugin_settings: dict[str, dict[str, Any]] = {}
    config_file: Optional[str] = None
    rest: list[str] = []
    no_plugins = False

    i = 0
    n = len(head)
    while i < n:
        a = head[i]

        # ---- --config FILE / --config=FILE ---- #
        if a == _CONFIG:
            if i + 1 < n:
                config_file = head[i + 1]
                i += 2
            else:
                rest.append(a)          # 缺值：留在流里交给 argparse 报错
                i += 1
            continue
        if a.startswith(_CONFIG_EQ):
            config_file = a[len(_CONFIG_EQ):]
            i += 1
            continue

        # ---- --no-plugins（头段任意位置） ---- #
        if a == _NO_PLUGINS:
            no_plugins = True
            i += 1
            continue

        # ---- -DKEY=VALUE（只收引导键；只支持连写） ---- #
        if (a.startswith("-D") and len(a) > 3 and a[2] != "-"
                and "=" in a[2:]):
            key, _, value = a[2:].partition("=")
            key = key.strip()
            if key not in BOOT_KEYS:
                err_console.print(
                    f"[red]-D 只接受引导键：{'、'.join(BOOT_KEYS)}"
                    f"（{key} 是运行期配置，请用 -c）[/red]")
                sys.exit(2)
            defines[key] = value
            i += 1
            continue

        # ---- -cplugin:<ns>:<key>=VALUE（本次运行的插件配置覆盖） ---- #
        # 必须排在通用 -c 之前：否则会被当成核心配置键 "plugin:ns:key" 收走。
        if a.startswith(_PLUGIN_OVERRIDE):
            spec, sep, raw_value = a[len(_PLUGIN_OVERRIDE):].partition("=")
            ns, colon, dot_key = spec.partition(":")
            if not sep or not ns.strip() or not colon or not dot_key.strip():
                _plugin_usage_error(a)
            # 值按标量解析（与 plugins config set 同一份实现），惰性 import
            # 让不写 -cplugin: 的启动路径零额外开销。
            from ..pipeline.overrides import parse_scalar
            plugin_settings.setdefault(ns.strip(), {})[dot_key.strip()] = \
                parse_scalar(raw_value)
            i += 1
            continue

        # ---- -cKEY=VALUE ---- #
        if (a.startswith("-c") and len(a) > 3 and a[2] != "-"
                and "=" in a[2:]
                and a[2:].partition("=")[0].strip() not in BOOT_KEYS):
            key, _, value = a[2:].partition("=")
            overrides[key] = value
            i += 1
            continue

        # ---- -cKEY + 下一 token「.SUB=VALUE」（两 token 形态） ---- #
        # ``-cplugin:`` 全部形态（含缺 ``=`` 的）都在上面那个分支就地报错，
        # 所以这里不会再见到 plugin: 前缀。
        if (a.startswith("-c") and len(a) > 2 and a[2] != "-"
                and "=" not in a[2:] and i + 1 < n):
            nxt = head[i + 1]
            if nxt.startswith(".") and "=" in nxt:
                key, _, value = nxt[1:].partition("=")
                if key and (a[2:] + "." + key) not in BOOT_KEYS:
                    overrides[a[2:] + "." + key] = value
                    i += 2
                    continue

        rest.append(a)
        i += 1

    if no_plugins:
        # 后置赋值：与改造前"最后再赋"的优先级一致（覆盖 -cplugin.enabled=true）
        overrides["plugin.enabled"] = "false"

    if tail is None:
        argv_out = rest
    else:
        argv_out = [*rest, _TERMINATOR, *tail]
    return ReservedArgs(overrides=overrides, defines=defines,
                        plugin_settings=plugin_settings,
                        config_file=config_file, argv=argv_out, tail=tail)


__all__ = ["BOOT_KEYS", "ReservedArgs", "extract_reserved", "split_terminator"]
