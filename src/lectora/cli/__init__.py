# -*- coding: utf-8 -*-
"""cli：命令行引导（保留参数剥离、Boot、Session、异常兜底）。

命令树在 :mod:`lectora.components.cli`，经 ``session.get[CliComponent]().run(argv)`` 执行。
"""
from ._main import main

__all__ = ["main"]
