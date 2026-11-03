# -*- coding: utf-8 -*-
"""组件域：每个直接子项恰好导出一个 Component 类。

``Session`` 本体不导入任何组件（否则 ``core`` 反向依赖上层）；由入口
（CLI / 测试夹具）import 需要的那几项，import 即完成注册。因此本包不做
聚合导入 —— 聚合会让「选一部分组件」失效。
"""

__all__: list[str] = []
