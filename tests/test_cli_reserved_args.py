# -*- coding: utf-8 -*-
"""保留参数统一解析（``cli/_reserved.py``）与 ``--`` 终止符的行为契约。

分两层：

- **直调**：``extract_reserved`` / ``split_terminator`` 的解析结果（快，
  覆盖边界形态与优先级）；
- **端到端**：以子进程跑 ``main.py``，验证终止符真的让保留参数失效
  （``--config`` / ``-c`` / ``-D`` 写在 ``--`` 之后就不再影响启动）。

终止符的核心不变式：**首个裸 ``--`` 之后的 token 一个都不解析**，逐字进
尾段；分隔符本身仍留在交给 argparse 的流里，让 argparse 自己的 ``--``
语义继续生效（非脚本命令的既有行为因此不变）。
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from src.cli._reserved import BOOT_KEYS, extract_reserved, split_terminator
from src.typecheck import Mode, resolve_mode, resolve_strict, split_flag

ROOT = Path(__file__).resolve().parent.parent
_PY = sys.executable
_TIMEOUT = 60

_COV_ARGS = ["-m", "coverage", "run", "--parallel-mode",
             "--source=src,plugins"]


def _run(*args: str, timeout: int = _TIMEOUT) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"      # rich 输出含 ▸ 等非 GBK 字符
    return subprocess.run(
        [_PY, *_COV_ARGS, "main.py", *args],
        cwd=str(ROOT), capture_output=True, text=True, timeout=timeout,
        encoding="utf-8", errors="replace", env=env,
    )


# --------------------------------------------------------------------------- #
# 切分
# --------------------------------------------------------------------------- #

class TestSplitTerminator:
    def test_no_separator(self):
        head, tail = split_terminator(["list", "-clog.level=W"])
        assert head == ["list", "-clog.level=W"]
        assert tail is None                 # None = 没写分隔符

    def test_middle(self):
        assert split_terminator(["list", "--", "-cx=y"]) == (["list"], ["-cx=y"])

    def test_at_end_is_empty_list(self):
        assert split_terminator(["list", "--"]) == (["list"], [])

    def test_only_separator(self):
        assert split_terminator(["--"]) == ([], [])

    def test_only_first_separator_splits(self):
        """其后的 ``--`` 属于尾段内容，原样保留。"""
        assert split_terminator(["run", "--", "a", "--", "b"]) == (
            ["run"], ["a", "--", "b"])

    def test_input_not_mutated(self):
        argv = ["list", "--", "x"]
        split_terminator(argv)
        assert argv == ["list", "--", "x"]


# --------------------------------------------------------------------------- #
# 头段：各保留参数
# --------------------------------------------------------------------------- #

class TestExtractHead:
    def test_c_key_value(self):
        r = extract_reserved(["-clog.level=WARNING", "list"])
        assert r.overrides == {"log.level": "WARNING"}
        assert r.argv == ["list"]
        assert r.tail is None

    def test_c_two_token_form(self):
        """``-cKEY`` + 下一 token ``.SUB=VALUE`` 拼成 ``KEY.SUB``。"""
        r = extract_reserved(["-cserver", ".auth=x", "list"])
        assert r.overrides == {"server.auth": "x"}
        assert r.argv == ["list"]

    def test_d_two_token_form(self):
        """``-D`` 与 ``-c`` 同一份口径（PowerShell 在点号处断词）。"""
        r = extract_reserved(["-Dtype", ".mode=trace", "list"])
        assert r.defines == {"type.mode": "trace"}
        assert r.argv == ["list"]

    def test_c_and_d_share_form(self):
        r = extract_reserved(
            ["-cserver", ".auth=x", "-Dtype", ".mode=debug", "list"])
        assert r.overrides == {"server.auth": "x"}
        assert r.defines == {"type.mode": "debug"}
        assert r.argv == ["list"]

    def test_c_boot_key_rejected(self):
        """``-c`` 不接受引导键：直接报错并提示改用 ``-D``。"""
        with pytest.raises(SystemExit) as ei:
            extract_reserved(["list", "-croot=."])
        assert ei.value.code == 3

    def test_d_boot_key(self):
        r = extract_reserved(["-Dtype.mode=debug", "list"])
        assert r.defines == {"type.mode": "debug"}
        assert r.overrides == {}
        assert r.argv == ["list"]

    @pytest.mark.parametrize("key", BOOT_KEYS)
    def test_every_boot_key_accepted(self, key):
        r = extract_reserved([f"-D{key}=x", "list"])
        assert r.defines == {key: "x"}

    def test_d_non_boot_key_exits_3(self):
        with pytest.raises(SystemExit) as ei:
            extract_reserved(["-Dlog.level=DEBUG", "list"])
        assert ei.value.code == 3

    def test_d_two_token_non_boot_key_exits_3(self):
        with pytest.raises(SystemExit) as ei:
            extract_reserved(["-Dlog", ".level=DEBUG", "list"])
        assert ei.value.code == 3

    def test_defines_and_overrides_kept_separate(self):
        """合并（``-c`` 覆盖 ``-D``）由调用方做，这里只保证不丢项。"""
        r = extract_reserved(["-cplugin.enabled=true", "-Droot=.", "list"])
        assert r.overrides == {"plugin.enabled": "true"}
        assert r.defines == {"root": "."}

    def test_config_two_token(self):
        r = extract_reserved(["list", "--config", "cfg.json"])
        assert r.config_file == "cfg.json"
        assert r.argv == ["list"]

    def test_config_eq_form(self):
        r = extract_reserved(["--config=cfg.json", "list"])
        assert r.config_file == "cfg.json"
        assert r.argv == ["list"]

    def test_config_missing_value_stays(self):
        """缺值不在剥离期报错：留在流里交给 argparse。"""
        r = extract_reserved(["list", "--config"])
        assert r.config_file is None
        assert r.argv == ["list", "--config"]

    def test_unknown_flag_stays_for_argparse(self):
        """不是保留参数的 token 一律留在流里（交给 argparse 报错）。"""
        r = extract_reserved(["list", "--nope"])
        assert r.overrides == {}
        assert r.argv == ["list", "--nope"]

    def test_split_flag_is_the_single_parser(self):
        """取值口径只有一份：``typecheck.split_flag`` 与保留参数解析同源。"""
        assert split_flag("-Dtype.mode=trace") == ("-D", "type.mode", "trace", 1)
        assert split_flag("-Dtype", ".mode=trace") == ("-D", "type.mode",
                                                     "trace", 2)
        assert split_flag("-cplugin.enabled=false") == ("-c", "plugin.enabled",
                                                      "false", 1)
        # 形态不合法 → 一个 token 都不消费
        assert split_flag("-Dtype") is None
        assert split_flag("-Dtype", "mode=trace") is None
        assert split_flag("-x") is None

    def test_two_token_form_reaches_both_consumers(self):
        """断词形态在保留参数解析与启动预扫描里得到同一个值。"""
        r = extract_reserved(["-Dtype", ".mode=trace", "list"])
        assert r.defines == {"type.mode": "trace"}
        assert resolve_mode(["-Dtype", ".mode=trace"]) is Mode.TRACE


# --------------------------------------------------------------------------- #
# 尾段：一个都不解析
# --------------------------------------------------------------------------- #

_TAIL = ["-clog.level=WARNING", "-Droot=.", "--config", "x.json",
         "-Ddata=.", "-Dlog.level=DEBUG"]


class TestTerminatorIsolation:
    def test_nothing_extracted_from_tail(self):
        r = extract_reserved(["list", "--", *_TAIL])
        assert r.overrides == {}
        assert r.defines == {}
        assert r.config_file is None
        assert r.tail == _TAIL

    def test_argv_keeps_separator_and_tail(self):
        """分隔符保留在 argparse 流里 —— 非脚本命令的 -- 语义因此不变。"""
        r = extract_reserved(["list", "--", *_TAIL])
        assert r.argv == ["list", "--", *_TAIL]

    def test_head_still_parsed(self):
        r = extract_reserved(
            ["-cplugin.enabled=false", "list", "--", "-Droot=."])
        assert r.overrides == {"plugin.enabled": "false"}
        assert r.tail == ["-Droot=."]

    def test_two_token_form_does_not_reach_into_tail(self):
        """``-cKEY`` 的配对 token 只在头段里找，不会越过分隔符。"""
        r = extract_reserved(["-cserver", "--", ".auth=x"])
        assert r.overrides == {}
        assert r.argv == ["-cserver", "--", ".auth=x"]

    def test_d_two_token_form_does_not_reach_into_tail(self):
        r = extract_reserved(["-Dtype", "--", ".mode=trace"])
        assert r.defines == {}
        assert r.argv == ["-Dtype", "--", ".mode=trace"]

    def test_empty_tail(self):
        r = extract_reserved(["list", "--"])
        assert r.tail == []
        assert r.argv == ["list", "--"]


# --------------------------------------------------------------------------- #
# typecheck 预扫描：同一份契约（只能就地截断，不能复用实现）
# --------------------------------------------------------------------------- #

class TestPluginOverrides:
    """``-cplugin:<ns>:<key>=<value>``：本次运行的插件配置覆盖（不落盘）。"""

    def test_parsed_into_plugin_settings(self):
        r = extract_reserved(["-cplugin:sudugu:min_interval=2.5"])
        assert r.plugin_settings == {"sudugu": {"min_interval": 2.5}}
        assert r.overrides == {}                # 不混进核心配置
        assert r.argv == []                     # 也不留给 argparse

    def test_scalar_values(self):
        """值按标量解析（与 plugins config set 同一份实现）。"""
        r = extract_reserved(["-cplugin:ns:a=true", "-cplugin:ns:b=7",
                              "-cplugin:ns:c=abc"])
        assert r.plugin_settings["ns"] == {"a": True, "b": 7, "c": "abc"}

    def test_dot_key(self):
        r = extract_reserved(["-cplugin:ns:http.timeout=5"])
        assert r.plugin_settings == {"ns": {"http.timeout": 5}}

    def test_core_plugin_keys_still_core(self):
        """``plugin.enabled`` 是核心配置键（点），与 ``plugin:``（冒号）不冲突。"""
        r = extract_reserved(["-cplugin.enabled=false"])
        assert r.overrides == {"plugin.enabled": "false"}
        assert r.plugin_settings == {}

    def test_after_terminator_not_parsed(self):
        """``--`` 之后逐字保留：脚本自己的 ``-cplugin:`` 参数不被吞掉。"""
        r = extract_reserved(["scripts", "run", "plug:x", "--",
                              "-cplugin:ns:a=1"])
        assert r.plugin_settings == {}
        assert r.tail == ["-cplugin:ns:a=1"]

    @pytest.mark.parametrize("bad", [
        "-cplugin:",                # 什么都没写
        "-cplugin:ns",              # 缺 key
        "-cplugin:ns=",             # 缺 key（有 =）
        "-cplugin::a=1",            # 缺 ns
        "-cplugin:ns:=1",           # key 为空
    ])
    def test_bad_shape_exits_2(self, bad, capsys):
        with pytest.raises(SystemExit) as e:
            extract_reserved([bad])
        assert int(e.value.code or 0) == 2
        assert "-cplugin:" in capsys.readouterr().err

    def test_two_token_form_rejected(self, capsys):
        """``-cplugin:ns`` + ``.a=1``（两 token 形态）不收：只认单 token 写法，
        且**不**误入核心 ``-c`` 变成未知配置键。"""
        with pytest.raises(SystemExit) as e:
            extract_reserved(["-cplugin:ns", ".a=1"])
        assert int(e.value.code or 0) == 2
        assert "-cplugin:" in capsys.readouterr().err


class TestTypecheckPreScan:
    def test_mode_before_terminator(self):
        assert resolve_mode(["-Dtype.mode=debug"], env={}) is Mode.DEBUG

    def test_mode_two_token_form(self):
        """PowerShell 断词后的形态也得认出来（否则 hook 按默认模式装）。"""
        assert resolve_mode(["-Dtype", ".mode=trace"], env={}) is Mode.TRACE

    def test_strict_two_token_form(self):
        assert resolve_strict(["-Dtype", ".strict=true"], env={}) is True

    def test_two_token_after_terminator_ignored(self):
        assert resolve_mode(["--", "-Dtype", ".mode=trace"], env={}) is Mode.PRODUCTIVE

    def test_mode_after_terminator_ignored(self):
        """脚本参数里的 -Dtype.mode=… 不得改掉启动行为。"""
        assert resolve_mode(["--", "-Dtype.mode=debug"], env={}) is Mode.PRODUCTIVE

    def test_strict_after_terminator_ignored(self):
        assert resolve_strict(["--", "-Dtype.strict=true"], env={}) is False

    def test_long_form_unaffected(self):
        assert resolve_mode(["--type-mode", "debug"], env={}) is Mode.DEBUG
        assert resolve_mode(["--type-mode=debug"], env={}) is Mode.DEBUG


# --------------------------------------------------------------------------- #
# 端到端：终止符真的让保留参数失效
# --------------------------------------------------------------------------- #

class TestTerminatorEndToEnd:
    """``list`` 子命令带可选位置参数：``--`` 之后的 token 会被它吸收。

    因此「保留参数是否仍被剥离」可以直接用退出码观察：
    被剥离 → 影响启动（``--config`` 指向不存在的文件 → 非 0）；
    不被剥离 → 只是普通位置参数（exit 0）。
    """

    def test_config_missing_file_fails(self):
        assert _run("list", "--config=no-such.json").returncode != 0

    def test_config_after_terminator_is_positional(self):
        assert _run("list", "--", "--config=no-such.json").returncode == 4

    def test_unknown_override_key_fails(self):
        assert _run("list", "-cno.such.key=1").returncode != 0

    def test_override_after_terminator_is_positional(self):
        # 位置参数是一个不存在的目录：走 list 的 4，而不是配置错误 3
        assert _run("list", "--", "-cno.such.key=1").returncode == 4

    def test_d_non_boot_key_rejected(self):
        assert _run("-Dlog.level=DEBUG", "list").returncode == 3

    def test_d_two_token_form_accepted(self, tmp_path):
        """断词形态（``-Dtype`` ``.mode=…``）不得漏成位置参数。

        ``sources list`` 需要一个配好的源；用 ``-Droot`` 指向临时项目，
        不依赖工作区 ``data/`` 里有没有 ``sources.json``。
        """
        (tmp_path / "data").mkdir()
        (tmp_path / "data" / "sources.json").write_text(
            '[{"id": "demo"}]', encoding="utf-8")
        r = _run(f"-Droot={tmp_path}", "-Dtype", ".mode=productive",
                 "sources", "list")
        assert r.returncode == 0, r.stderr

    def test_d_two_token_non_boot_key_rejected(self):
        assert _run("-Dlog", ".level=DEBUG", "list").returncode == 3

    def test_d_after_terminator_is_positional(self):
        r = _run("list", "--", "-Dlog.level=DEBUG")
        assert r.returncode == 4
        assert "-D 只接受引导键" not in r.stdout + r.stderr

    def test_plugin_disable_is_a_config_key(self):
        """停用插件是配置键，不是保留参数。"""
        assert _run("-cplugin.enabled=false", "list").returncode == 0

    def test_terminator_keeps_argparse_semantics(self):
        """``--`` 只停**保留参数解析**，不改变 argparse 自己的结构语义。

        分隔符原样进入 argparse 流，所以 ``-- list`` 依旧被分派到 list 子命令
        —— 被停掉的只有保留参数：头段的 ``-c`` 照常生效。
        """
        assert _run("-cplugin.enabled=false", "--", "list").returncode == 0
