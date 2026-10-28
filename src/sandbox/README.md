# 沙箱

调试控制台与插件共用的一套受限执行环境。

## 四层

| 模块 | 管什么 |
|---|---|
| `marks.py` | 模块用 `__safe__ = [...]` 或 `@safe` 声明哪些名字可以交给沙箱 |
| `policy.py` | 编译期：放宽 `_` 前缀、`import`、`AnnAssign`、`AugAssign`；继续拒 `import *`、`nonlocal`、`metaclass=` 与帧属性 |
| `namespace.py` | 运行期：受限内建 + 逃逸黑名单（`__class__` / `__globals__` / `__code__` / `gi_frame` …） |
| `imports.py` + `loader.py` | `import` 白名单与插件模块的受限加载（包语义、相对导入、`sys.modules` 回收） |

## 边界

- **模块级 `__safe__` 才是放行依据，`__all__` 不是。** `src.core.config.__all__`
  含 `read_json` / `write_json_atomic`（任意路径 I/O）、`AppConfig`（读配置）；
  按 `__all__` 放行等于把文件系统一起交出去。
- **编译期放行 ≠ 运行期放行。** `obj.__class__` 能编过，取值时被
  `ESCAPE_ATTRS` 挡下；`getattr` / `setattr` / `delattr` 同步包装，不留第二个入口。
- **标准库拿真实模块，插件模块拿受限编译产物。** 边界在「能不能拿到」和
  「拿到后能不能顺着对象图爬出去」，不在「标准库内部也用受限内建」。
- **宿主对象的私有字段也在黑名单里。** `PluginContext._ctx` 后面挂着
  `vfs` / `http` / `out_dir`，`PluginContext.__getattribute__` 先把下划线名挡掉。

## 逃生阀

`plugin.sandbox.enabled=false` 回到旧的全权限导入；插件自身无权关闭，只能在
`plugin.json` 的 `sandbox.allow` 里申请追加模块，申请内容进入信任确认。

## 测试

- `tests/test_sandbox.py`：策略放宽/拒绝、逃逸黑名单、模块名单。
- `tests/test_plugin_sandbox.py`：包语义、相对导入、命名空间包、`allow` 追加。
- `tests/test_debug_console.py`：调试控制台复用同一底座后行为不变。
