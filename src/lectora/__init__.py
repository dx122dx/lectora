# -*- coding: utf-8 -*-
"""临高启明本地阅读器 · 内部包。

**typeguard import hook 的唯一安装点**：hook 只对「安装之后被导入」的模块生
效，因此必须在这里、且早于任何 ``lectora.*`` 子模块导入之前调用
:func:`lectora.typecheck.autoinstall`。

由此产生两条约束，**改动此文件时请遵守**：

- 除 ``lectora.typecheck`` 外，不要在顶部 import 任何 ``lectora`` 子模块；
- ``lectora/typecheck.py`` 自身只能依赖标准库（它必须在 hook 装好之前可导入）。
"""
from lectora.typecheck import autoinstall

autoinstall()
