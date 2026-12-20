# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""agent.py 的 agentsShared 注入与调试组件的共享命名空间挂载。"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

from lectora.core.session import Session

ROOT = Path(__file__).resolve().parents[2]
DEBUG_COMPONENT = ROOT / "tools" / "debug_component.py"
DEBUG_REPL = ROOT / "tools" / "debug_repl.py"


def _load_agent():
    name = "_agent_shared_probe"
    spec = importlib.util.spec_from_file_location(name, ROOT / "agent.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def test_agent_injects_same_shared_namespace(tmp_path: Path) -> None:
    agent = _load_agent()
    first = tmp_path / "first_agent.py"
    second = tmp_path / "second_agent.py"
    first.write_text("SHARED = agentsShared\n", encoding="utf-8")
    second.write_text("SHARED = agentsShared\n", encoding="utf-8")

    m1 = agent._load(agent._Spec(str(first), ""), 1)
    m2 = agent._load(agent._Spec(str(second), ""), 2)

    assert isinstance(agent.agentsShared, SimpleNamespace)
    assert m1 is not None and m2 is not None
    assert m1.SHARED is agent.agentsShared is m2.SHARED


def test_debug_component_registers_and_mounts_private_namespace(capsys) -> None:
    agent = _load_agent()
    component = agent._load(agent._Spec(str(DEBUG_COMPONENT), ""), 1)
    assert component is not None

    component.agentmain("")
    assert "已注册" in capsys.readouterr().err
    component.agentmain("")
    assert "跳过" in capsys.readouterr().err

    assert "DebugComponent" not in vars(agent.agentsShared)
    shared = vars(agent.agentsShared)["_debugging_shared_namespace"]
    assert shared.DebugComponent is component.DebugComponent
    view = Session.current().get[shared.DebugComponent]()
    assert type(view).__name__ == "DebugView"


def test_debug_repl_mounts_shared_and_private_namespace() -> None:
    agent = _load_agent()
    repl = agent._load(agent._Spec(str(DEBUG_REPL), ""), 1)
    assert repl is not None

    ns = repl._namespace()

    assert ns["agentsShared"] is agent.agentsShared
    assert ns["shared"] is getattr(agent.agentsShared,
                                   "_debugging_shared_namespace")
