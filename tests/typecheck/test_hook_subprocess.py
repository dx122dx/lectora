# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""tools/typeguard_hook.py 的加载与生效验证。

hook 对已导入模块无效，且会改写进程级的 typeguard 配置，所以行为验证放在
subprocess 里跑 —— 同一解释器里反复 install/uninstall 会互相污染。
"""
import importlib.util
import subprocess
import sys
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HOOK = ROOT / "tools" / "typeguard_hook.py"


def _run(script: str) -> "subprocess.CompletedProcess[str]":
    return subprocess.run([sys.executable, "-c", script], capture_output=True,
                          text=True, timeout=120, cwd=str(ROOT))


def _load_agent():
    spec = importlib.util.spec_from_file_location("_agent_probe",
                                                  ROOT / "agent.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module    # dataclass 要求模块先登记，与 agent._load 同口径
    spec.loader.exec_module(module)
    return module


def test_agent_can_load_hook_module():
    agent = _load_agent()
    loaded = agent._load(agent._Spec(str(HOOK), ""), 1)
    assert loaded is not None
    assert callable(getattr(loaded, "premain", None))


def test_premain_records_without_raising_and_honours_ignore(tmp_path: Path):
    pkg = tmp_path / "lectora"
    (pkg / "cli").mkdir(parents=True)
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "cli" / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "bad.py").write_text("def f(x: int) -> int:\n    return x\n",
                                encoding="utf-8")
    (pkg / "cli" / "bad.py").write_text("def g(x: int) -> int:\n    return x\n",
                                        encoding="utf-8")

    script = textwrap.dedent(f"""
        import importlib.util, sys
        sys.path.insert(0, {str(tmp_path)!r})
        spec = importlib.util.spec_from_file_location("_hook", {str(HOOK)!r})
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        module.premain("")
        import lectora.bad
        import lectora.cli.bad
        print("ret:", lectora.bad.f("x"))
        print("ret2:", lectora.cli.bad.g("x"))
        print("OK")
    """)

    proc = _run(script)
    assert proc.returncode == 0, proc.stderr
    assert "OK" in proc.stdout
    assert "[internal]" in proc.stderr
    assert "lectora.bad" in proc.stderr
    assert "lectora.cli" not in proc.stderr


def test_missing_typeguard_is_reported_not_raised():
    script = textwrap.dedent(f"""
        import importlib.util, sys
        sys.modules["typeguard"] = None
        spec = importlib.util.spec_from_file_location("_hook", {str(HOOK)!r})
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        module.premain("")
        print("OK")
    """)

    proc = _run(script)
    assert proc.returncode == 0, proc.stderr
    assert "OK" in proc.stdout
    assert "未安装" in proc.stderr
