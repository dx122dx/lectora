# -*- coding: utf-8 -*-
"""基础设施层：进程环境（Session 及其资源表）、引导期数据、输出、通用工具、
标识符、HTTP、日志作用域。

本包只放**与业务无关、任何层都可依赖**的能力；配置、路径布局与运行期视图
分别在 ``lectora.config`` / ``lectora.paths`` / ``lectora.runtime``。
为防止额外拉起重依赖，此包入口不做聚合导入。
"""

__all__: list[str] = []
