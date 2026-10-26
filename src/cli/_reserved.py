# -*- coding: utf-8 -*-
"""CLI 启动期的**保留参数**统一解析（``-c`` / ``-D`` / ``--config`` / ``--no-plugins``）。

为什么要统一：这四个开关都必须在 argparse **之前**剥离 —— ``-D`` 决定 hook
安装与项目根、``-c`` 决定 AppConfig 怎么装配、``--config`` 决定读哪份配置、
``--no-plugins`` 是应急开关。分成多个 ``_extract_*`` 各扫一遍原始 argv 时，
优先级只能靠调用点的排列顺序表达；只有一个入口 :func:`extract_reserved`，
优先级在函数体里一眼可见。

终止符 ``--``：首个**裸** ``--``（token 恰好等于 ``"--"``）之后的 token
**一律不再解析**保留参数，而是原样交给消费者 —— ``scripts run`` 的脚本参数
就是靠它躲开 ``-c`` / ``-D`` 的剥离。分隔符**本身保留**在交给 argparse 的
token 流里，让 argparse 自己的 ``--`` 语义（其后按位置参数处理）继续生效。

行为细节：

- ``-D`` 只收 :data:`BOOT_KEYS`，其它键 → 打印错误并 ``sys.exit(2)``；
- ``-c`` **不**接受引导键：给了就打印错误并 ``sys.exit(2)``（提示改用 ``-D``）；
- ``-D`` / ``-c`` 同一份取值口径，两种形态：``-XKEY=VALUE``（连写）与
  ``-XKEY`` + 下一 token ``.SUB=VALUE``（Windows PowerShell 在点号处断词，
  ``-Dtype.mode=trace`` 到达进程时就是 ``-Dtype`` ``.mode=trace``）；
- ``--config`` 缺值时把 ``--config`` 留在 token 流里（交给 argparse 报错）；
- ``--no-plugins`` 在**头段**任意位置生效，且**覆盖** ``-cplugin.enabled=true``
  （先建字典、最后再赋值，故开关胜出）；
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
from ._exit import Exit

#: 引导键：必须早于 src 子模块加载 / 配置装配生效，只能经 ``-D`` 传入
#: （``-c`` 一律按未知键拒绝）。与 ``typecheck.CLI_MODE_KEY``、
#: ``core.config._BOOT_KEYS`` 保持一致（有对齐测试守着）。
BOOT_KEYS = ("root", "data", "type.mode", "type.strict", "config.fail-fast")

_TERMINATOR = "--"
_NO_PLUGINS = "--no-plugins"
_CONFIG = "--config"
_CONFIG_EQ = _CONFIG + "="
#: 插件配置覆盖的键前缀（``-cplugin:<ns>:<key>=<value>``）。
_PLUGIN_OVERRIDE = "-cplugin:"
#: 引导键开关（``-D``）与运行期配置键开关（``-c``）：取值口径完全一致，
#: 差别只在「哪些键允许」。
_DEFINE_FLAG = "-D"
_OVERRIDE_FLAG = "-c"


def _plugin_usage_error(arg: str) -> None:
    err_console.print(
        f"[red]-cplugin: 的形态是 -cplugin:<ns>:<key>=<value>"
        f"（得到 {arg!r}）[/red]")
    sys.exit(int(Exit.USAGE))


def _boot_key(key: str) -> str:
    """``-D`` 的键必须是引导键，否则打印错误并 ``sys.exit(2)``。"""
    key = key.strip()
    if key not in BOOT_KEYS:
        err_console.print(
            f"[red]-D 只接受引导键：{'、'.join(BOOT_KEYS)}"
            f"（{key} 是运行期配置，请用 -c）[/red]")
        sys.exit(int(Exit.CONFIG))
    return key


def _flag_key_value(token: str, nxt: Optional[str]
                    ) -> Optional[tuple[str, str, str, int]]:
    """``-D`` / ``-c`` 的键值：返回 ``(前缀, 键, 值, 消费的 token 数)``。

    只认两种形态（``-cplugin:`` 由调用方先行处理，走不到这里）：

    - 连写 ``-XKEY=VALUE``；
    - 断词 ``-XKEY`` + 下一 token ``.SUB=VALUE`` → 键拼回 ``KEY.SUB``。
      Windows PowerShell 会把 ``-Dtype.mode=trace`` 拆成 ``-Dtype`` +
      ``.mode=trace``，所以两 token 形态必须收。

    不是这两种形态（含空子键、缺 ``=``）→ ``None``，一个 token 都不消费。
    """
    if (token[:2] not in (_DEFINE_FLAG, _OVERRIDE_FLAG)
            or token[2:3] in ("", "-")):
        return None
    body = token[2:]
    if "=" in body:
        key, _, value = body.partition("=")
        return token[:2], key, value, 1
    nxt = nxt or ""
    sub, sep, value = nxt[1:].partition("=")
    if not (nxt.startswith(".") and sep and sub.strip()):
        return None
    return token[:2], f"{body}.{sub}", value, 2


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

        # ---- -cplugin:<ns>:<key>=VALUE（本次运行的插件配置覆盖） ---- #
        # 必须排在通用 -c / -D 之前：否则会被当成核心配置键 "plugin:ns:key" 收走。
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

        # ---- -D / -c：同一份取值口径，差别只在「哪些键允许」 ---- #
        # -D 只收引导键；-c 不收引导键（原样留给 argparse 报未知选项）。
        # ``-cplugin:`` 全部形态（含缺 ``=`` 的）都在上面就地报错，走不到这里。
        kv = _flag_key_value(a, head[i + 1] if i + 1 < n else None)
        if kv is not None:
            flag, key, value, step = kv
            if flag == _DEFINE_FLAG:
                defines[_boot_key(key)] = value
                i += step
                continue
            key = key.strip()
            if key in BOOT_KEYS:
                err_console.print(
                    f"[red]-c 不接受引导键：{key}[/red]\n"
                    f"（引导键只能用 -D，如 -D{key}=…）")
                sys.exit(int(Exit.CONFIG))
            overrides[key] = value
            i += step
            continue

        rest.append(a)
        i += 1

    if no_plugins:
        # 最后再赋：--no-plugins 必须盖住 -cplugin.enabled=true
        overrides["plugin.enabled"] = "false"

    if tail is None:
        argv_out = rest
    else:
        argv_out = [*rest, _TERMINATOR, *tail]
    return ReservedArgs(overrides=overrides, defines=defines,
                        plugin_settings=plugin_settings,
                        config_file=config_file, argv=argv_out, tail=tail)


__all__ = ["BOOT_KEYS", "ReservedArgs", "extract_reserved", "split_terminator"]
