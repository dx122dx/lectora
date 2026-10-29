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

- **这不是安全边界。** 沙箱收窄的是「能导入哪些模块、能拿到什么对象」，名单里的
  模块本身是真实对象：放行 `os` / `sys` / `socket` 就等于把对应能力完整交出，
  无法阻止恶意代码。是否信任插件由用户自行判断
  （分级清单见 `docs/plugin_sandbox_audit.md`）。
- **模块级 `__safe__` 才是放行依据，`__all__` 不是。** `src.core.config.__all__`
  含 `read_json` / `write_json_atomic`（任意路径 I/O）、`AppConfig`（读配置）；
  按 `__all__` 放行等于把文件系统一起交出去。
- **编译期放行 ≠ 运行期放行。** `obj.__class__` 能编过，取值时被
  `ESCAPE_ATTRS` 挡下；`getattr` / `setattr` / `delattr` 同步包装，不留第二个入口。
- **标准库拿真实模块，插件模块拿受限编译产物。** 边界在「能不能拿到」和
  「拿到后能不能顺着对象图爬出去」，不在「标准库内部也用受限内建」。
- **宿主对象的私有字段也在黑名单里。** `PluginContext._ctx` 后面挂着
  `vfs` / `http` / `out_dir`，`PluginContext.__getattribute__` 先把下划线名挡掉。
- **目录与文件句柄下发受限对象，不是真实路径。** `src/core/pathjail.py` 的
  `PathJail` 只暴露根内相对路径，真实根放在模块级注册表（弱引用键控），对象上
  没有承载它的槽位；`SafeHandle` 抹掉 `.name`。`real_path()` 是宿主专用入口，
  该模块不在默认名单里。

## 逃生阀

`sandbox.enabled=false` 回到旧的全权限导入；插件自身无权关闭，只能在
`plugin.json` 的 `sandbox.requires` 里申请模块，与用户配置并集合并后生效，
放宽项进入信任确认。

## 测试

- `tests/test_sandbox.py`：策略放宽/拒绝、逃逸黑名单、模块名单。
- `tests/test_plugin_sandbox.py`：包语义、相对导入、命名空间包、`requires` 合并。
- `tests/test_pathjail.py`：根内读写、越界拒绝、交互面不泄露真实路径。
- `tests/test_debug_console.py`：调试控制台复用同一底座后行为不变。
