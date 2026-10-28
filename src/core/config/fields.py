# -*- coding: utf-8 -*-
"""配置字段元数据与索引。

FIELDS 用**嵌套字典**表达层级（结构即层级，键即 JSON 原始名称）：

    FIELDS = {"plugin": {"trusted": Field(...)}}

每个叶子是一个 ``Field``，只描述该配置项的元数据（类型 / 默认值 / 说明…）。
字段的**唯一标识**是它在 FIELDS 里的路径：``ALL_FIELDS`` 是预计算的
``((key_path, Field), ...)`` 扁平视图，id 为 ``".".join(path)``，快照的
属性路径为各段 ``-`` → ``_``。Field 上不重复携带任何名称。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Iterator, Optional

from ...sentinels import MISSING
from .adapters import (BOOL, JSON, PATH, PATH_LIST, PATH_OPT, STR,
                       ConfigType, FloatType, IntType)
from ...sandbox.defaults import default_modules
from .validation import (ASKING_CODE_MAX_LEN, DEFAULT_AUTH_GROUPS,
                         module_tree_value, normalize_auth_groups,
                         proxied_tree_value, type_mode_value)

# =========================================================================== #
# Field
# =========================================================================== #

@dataclass(frozen=True)
class Field:
    """单个配置项的元数据。

    不含 key / name——两者都由它在 FIELDS 里的位置（路径）决定。
    """

    type: ConfigType               # 类型适配器（负责类型转换）
    default: Any = None
    description: str = ""
    # 取值校验 / 归一：入参为适配后的值，返回替换值，非法抛 ValueError
    validator: Optional[Callable[[Any], Any]] = None


# =========================================================================== #
# FIELDS（嵌套结构）
# =========================================================================== #

FIELDS: dict[str, Any] = {
    # -------- 路径 -------- #
    "content": Field(PATH, "content",
                     description="章节库根目录（VFS 根）"),
    "assets": Field(PATH, "assets",
                    description="资源缓存根目录"),
    "sources": Field(PATH_LIST, ["data/sources.json"],
                     description="数据源配置文件（os.pathsep 分隔）"),
    "export-config": Field(PATH_LIST, ["data/exports.json"],
                           description="导出格式配置文件（os.pathsep 分隔）"),
    "overrides": Field(PATH, "data/overrides",
                       description="覆盖表目录（*.json 合并；"
                                   "source / export / pipeline）"),

    # -------- 插件 -------- #
    "plugins": Field(PATH, "plugins",
                     description="插件目录"),
    "plugin": {
        "enabled": Field(BOOL, True,
                         description="是否加载插件"),
        "trusted": Field(BOOL, False,
                         description="跳过插件首次信任询问"
                                     "（用于 CI / 可信环境）"),
        "strict": Field(BOOL, False,
                        description="插件加载失败是否终止"),
        "sandbox": {
            "enabled": Field(
                BOOL, True,
                description="插件代码在受限沙箱里执行（关掉即回到"
                            "全权限导入，只建议在完全可信的环境里这么做）"),
            "proxied": Field(
                JSON, default_modules(),
                description="沙箱可导入的模块树：true = 整模块放行；"
                            "对象 = 只放下列子模块；名称数组 / 属性名字符串"
                            "（如 __safe__）= 逐名放行。插件可在 plugin.json"
                            " 的 sandbox.allow 里追加模块",
                validator=module_tree_value),
        },
    },

    # -------- 日志 -------- #
    "log": {
        "level": Field(STR, "INFO",
                       description="日志级别：DEBUG / INFO / WARNING / "
                                   "ERROR / CRITICAL；"
                                   "支持分模块 a=LVL,b=LVL"),
        "file": Field(PATH_OPT, None,
                      description="额外写入的日志文件"
                                  "（DEBUG 全量、含日期）；留空 = 不写"),
        "stream": Field(STR, "stdout",
                        description="日志与进度条的输出流："
                                    "stdout（默认，2> 重定向后仍可见）"
                                    " / stderr"),
    },

    # -------- 网络 / 服务 -------- #
    "server": {
        "host": Field(STR, "127.0.0.1",
                      description="browse 服务默认监听地址"),
        "port": Field(IntType(min=1, max=65535), 8000,
                      description="browse 服务默认监听端口（1-65535）"),
        # 网页授权（权限组 / cookie 有效期）
        "auth": {
            "cookie-days": Field(
                IntType(min=0, strict=False), 30,
                description="浏览器授权 cookie 的有效天数；"
                            "0 = 会话级（关浏览器即失效）；"
                            "token-max-ttl 生效时改由它决定 cookie 存活"),
            "token-ttl": Field(
                IntType(min=0), 86400,
                description="browse token 单次有效期（秒）：页面会自动续期，"
                            "默认 86400 = 24 小时；"
                            "0 = 不过期"),
            "token-max-ttl": Field(
                IntType(min=0), 2592000,
                description="token 续期的绝对上限（自签发起算的秒数）："
                            "默认 2592000 = 30 天；0 = 不限制"),
            "groups": Field(
                JSON, DEFAULT_AUTH_GROUPS,
                description="网页可申请的权限组：组名 → {label, permission[]"
                            "（通配符）, type: required|default|optional}；"
                            "配置后整体覆盖内置默认",
                validator=normalize_auth_groups),
            "asking-code": {
                "length": Field(
                    IntType(min=0, max=ASKING_CODE_MAX_LEN), 6,
                    description="网页授权的人工核对码位数：0 = 不使用核对码"
                                "（退回 y/N 确认），正数 = N 位数字；"
                                f"上限 {ASKING_CODE_MAX_LEN}"),
                "shown-in-console": Field(
                    BOOL, True,
                    description="是否把核对码打印到服务端控制台"
                                "（浏览器窗口始终显示核对码）"),
            },
        },
        # 调试控制台：浏览器里执行受限 Python；默认关闭，避免任何已登录
        # 会话都能触达「执行代码」这条高权路径。
        "debug": {
            "enabled": Field(
                BOOL, False,
                description="启用 /debug 调试控制台：可在浏览器执行受限 "
                            "Python；仅建议本机调试时临时打开"),
            "session-ttl": Field(
                IntType(min=0), 1800,
                description="调试会话空闲回收时长（秒）：0 = 不回收；"
                            "回收即丢弃会话命名空间与明文 token"),
            "max-sessions": Field(
                IntType(min=1), 8,
                description="同时保留的调试会话上限；超限淘汰最久未用者"),
            "max-output": Field(
                IntType(min=0), 20000,
                description="单次执行回显的字符上限；0 = 不截断"),
            "exec-timeout": Field(
                FloatType(min=0), 10.0,
                description="单条命令的执行超时（秒）：超时后不再等待并报错，"
                            "命令可能仍在后台运行；0 = 不限制"),
            "proxied": Field(
                JSON, {},
                description="src 代理的可达名单（属性树：值可以是子树、"
                            "名称来源属性名（如 __all__）或名称数组；"
                            "未列入的属性一律报错）",
                validator=proxied_tree_value),
        },
    },

    # -------- 导出 -------- #
    "export": {
        "warm-images": Field(BOOL, True,
                             description="导出时预热图片"
                                         "（下载到本地缓存）"),
    },

    # -------- 任务 -------- #
    "tasks": {
        "dir": Field(PATH, "tasks",
                     description="任务工作/产物根目录（temp 与 product 两区）"),
        "task-ttl": Field(
            FloatType(min=0), 1800.0,
            description="无产物结束态任务在内存表保留的秒数；0 = 不自动回收"),
        "max-tasks": Field(
            IntType(min=0), 200,
            description="无产物结束态任务的表容量；0 = 不限"),
        "stale-after": Field(
            FloatType(min=0), 3600.0,
            description="运行中任务无心跳多久判僵尸（秒）；0 = 不判"),
        "log-limit": Field(
            IntType(min=0), 200,
            description="每个任务保留的日志条数；0 = 不保留"),
        "product-ttl": Field(
            FloatType(min=0), 86400.0,
            description="普通任务产物的保留秒数；0 = 不自动过期"),
        "web-product-ttl": Field(
            FloatType(min=0), 7200.0,
            description="网页导出产物的保留秒数；0 = 不自动过期"),
        "product-max-size": Field(
            IntType(min=0), 2147483648,
            description="产物总量上限（字节）；0 = 不限"),
        "orphan-grace": Field(
            FloatType(min=0), 3600.0,
            description="无索引归属的产物目录宽限秒数"),
        "sweep-interval": Field(
            FloatType(min=0), 600.0,
            description="后台清理周期（秒）；0 = 不启动后台清理"),
    },

    # -------- 类型检查 -------- #
    "type": {
        "mode": Field(STR, "productive",
                      description="类型检查模式：trace（全量运行时检查 +"
                                  " 记录并继续）/ debug（关键模块 + 即抛）"
                                  " / productive（默认，仅外部边界校验）"
                                  " / optimized（全部关闭）；"
                                  "hook 安装早于配置装配，改模式请用"
                                  " -Dtype.mode= 或环境变量 READER_TYPE_MODE",
                      validator=type_mode_value),
        "strict": Field(BOOL, False,
                        description="外部边界校验失败是否抛错"
                                    "（默认只告警记录，不中断）"),
    },
}


# =========================================================================== #
# 扁平视图
# =========================================================================== #

def _iter_all_fields(
        table: dict, prefix: tuple[str, ...] = (),
) -> Iterator[tuple[tuple[str, ...], Field]]:
    for k, v in table.items():
        if isinstance(v, dict):
            yield from _iter_all_fields(v, prefix + (k,))
        else:
            yield prefix + (k,), v


ALL_FIELDS: tuple[tuple[tuple[str, ...], Field], ...] = tuple(
    _iter_all_fields(FIELDS)
)

FIELD_BY_PATH: dict[tuple[str, ...], Field] = dict(ALL_FIELDS)


def _lookup_nested(data: dict, path: tuple[str, ...]) -> Any:
    """按 path 从嵌套 dict 取值；缺失返回 ``MISSING``。

    与 ``data.get(k)`` 的区别：显式写入 ``None`` 也视为"命中"（返回 None）。
    """
    cur: Any = data
    for seg in path:
        if not isinstance(cur, dict) or seg not in cur:
            return MISSING
        cur = cur[seg]
    return cur


def split_key(s: str) -> tuple[str, ...]:
    """把 ``-c`` 的 key 字符串拆成 tuple；不拆 ``-``。

    ``"plugin.trusted"``      → ``("plugin", "trusted")``
    ``"export-config"``       → ``("export-config",)``
    ``"export.warm-images"``  → ``("export", "warm-images")``
    """
    return tuple(p for p in str(s or "").split(".") if p)


__all__ = [
    "Field", "FIELDS", "ALL_FIELDS", "FIELD_BY_PATH", "split_key",
]
