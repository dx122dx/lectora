# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""cli：命令行引导（保留参数剥离、Boot、Session、异常兜底）。

命令树在 :mod:`lectora.components.cli`，经 ``session.get[CliComponent]().run(argv)`` 执行。
"""
from ._main import main

__all__ = ["main"]
