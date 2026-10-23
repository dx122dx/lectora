# -*- coding: utf-8 -*-
"""配置字段元数据与索引。

FIELDS 用**嵌套字典**表达层级（结构即层级，键即 JSON 原始名称）：

    FIELDS = {"plugin": {"trusted": Field(...)}}

每个叶子是一个 ``Field``，只描述该配置项的元数据（属性名 / 类型 / 默认值…）。
``ALL_FIELDS`` 是预计算的 ``((key_path, Field), ...)`` 扁平视图；配置项的
id 由它在 FIELDS 里的路径派生（``".".join(path)``），不在 Field 上重复。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Optional

from .adapters import (BOOL, FLOAT, INT, JSON, PATH, PATH_LIST, PATH_OPT, STR,
                       ConfigType)
from .validation import (DEFAULT_AUTH_GROUPS, asking_code_length,
                         clamp_min_zero, non_negative, normalize_auth_groups,
                         type_mode_value)

# =========================================================================== #
# Field
# =========================================================================== #

@dataclass(frozen=True)
class Field:
    """单个配置项的元数据。

    不含 key 字段——key 由它在 FIELDS 里的位置（路径）决定。
    """

    name: str                      # Python 属性名，如 "plugin_trusted"
    type: ConfigType               # 类型适配器（负责类型转换）
    default: Any = None
    description: str = ""
    # 取值校验 / 归一：入参为适配后的值，返回替换值，非法抛 ValueError
    validator: Optional[Callable[[Any], Any]] = None


# =========================================================================== #
# FIELDS（嵌套结构）
# =========================================================================== #

_TASKS_NON_NEGATIVE = "0 = 不自动执行 / 不限制"

FIELDS: dict[str, Any] = {
    # -------- 路径 -------- #
    "content": Field("content_dir", PATH, "content",
                     description="章节库根目录（VFS 根）"),
    "assets": Field("assets_dir", PATH, "assets",
                    description="资源缓存根目录"),
    "sources": Field("sources_files", PATH_LIST, ["data/sources.json"],
                     description="数据源配置文件（os.pathsep 分隔）"),
    "export-config": Field("export_config_files", PATH_LIST,
                           ["data/exports.json"],
                           description="导出格式配置文件（os.pathsep 分隔）"),
    "overrides": Field("overrides_dir", PATH, "data/overrides",
                       description="覆盖表目录（*.json 合并；"
                                   "source / export / pipeline）"),

    # -------- 插件 -------- #
    "plugins": Field("plugins_dir", PATH, "plugins",
                     description="插件目录"),
    "plugin": {
        "enabled": Field("plugin_enabled", BOOL, True,
                         description="是否加载插件"),
        "trusted": Field("plugin_trusted", BOOL, False,
                         description="跳过插件首次信任询问"
                                     "（用于 CI / 可信环境）"),
        "strict": Field("plugin_strict", BOOL, False,
                        description="插件加载失败是否终止"),
    },

    # -------- 日志 -------- #
    "log": {
        "level": Field("log_level", STR, "INFO",
                       description="日志级别：DEBUG / INFO / WARNING / "
                                   "ERROR / CRITICAL；"
                                   "支持分模块 a=LVL,b=LVL"),
        "file": Field("log_file", PATH_OPT, None,
                      description="额外写入的日志文件"
                                  "（DEBUG 全量、含日期）；留空 = 不写"),
        "stream": Field("log_stream", STR, "stdout",
                        description="日志与进度条的输出流："
                                    "stdout（默认，2> 重定向后仍可见）"
                                    " / stderr"),
    },

    # -------- 网络 / 服务 -------- #
    "server": {
        "host": Field("server_host", STR, "127.0.0.1",
                      description="browse 服务默认监听地址"),
        "port": Field("server_port", INT, 8000,
                      description="browse 服务默认监听端口"),
        # 网页授权（权限组 / cookie 有效期）
        "auth": {
            "cookie-days": Field(
                "server_auth_cookie_days", INT, 30,
                description="浏览器授权 cookie 的有效天数；"
                            "0 = 会话级（关浏览器即失效）；"
                            "token-max-ttl 生效时改由它决定 cookie 存活",
                validator=clamp_min_zero),
            "token-ttl": Field(
                "server_auth_token_ttl", INT, 86400,
                description="browse token 单次有效期（秒）：页面会自动续期，"
                            "默认 86400 = 24 小时；"
                            "0 = 不过期",
                validator=non_negative("0 = 不过期，正数 = 单次有效期秒数")),
            "token-max-ttl": Field(
                "server_auth_token_max_ttl", INT, 2592000,
                description="token 续期的绝对上限（自签发起算的秒数）："
                            "默认 2592000 = 30 天；0 = 不限制",
                validator=non_negative("0 = 不限制，正数 = 续期绝对上限秒数")),
            "groups": Field(
                "server_auth_groups", JSON, DEFAULT_AUTH_GROUPS,
                description="网页可申请的权限组：组名 → {label, permission[]"
                            "（通配符）, type: required|default|optional}；"
                            "配置后整体覆盖内置默认",
                validator=normalize_auth_groups),
            "asking-code": {
                "length": Field(
                    "server_auth_asking_code_length", INT, 6,
                    description="网页授权的人工核对码位数：0 = 不使用核对码"
                                "（退回 y/N 确认），正数 = N 位数字；负数非法",
                    validator=asking_code_length),
                "shown-in-console": Field(
                    "server_auth_asking_code_shown_in_console", BOOL, True,
                    description="是否把核对码打印到服务端控制台"
                                "（浏览器窗口始终显示核对码）"),
            },
        },
    },

    # -------- 导出 -------- #
    "export": {
        "warm-images": Field("export_warm_images", BOOL, True,
                             description="导出时预热图片"
                                         "（下载到本地缓存）"),
    },

    # -------- 任务 -------- #
    "tasks": {
        "dir": Field("tasks_dir", PATH, "tasks",
                     description="任务工作/产物根目录（temp 与 product 两区）"),
        "task-ttl": Field(
            "tasks_task_ttl", FLOAT, 1800.0,
            description="无产物结束态任务在内存表保留的秒数；0 = 不自动回收",
            validator=non_negative(_TASKS_NON_NEGATIVE)),
        "max-tasks": Field(
            "tasks_max_tasks", INT, 200,
            description="无产物结束态任务的表容量；0 = 不限",
            validator=non_negative(_TASKS_NON_NEGATIVE)),
        "stale-after": Field(
            "tasks_stale_after", FLOAT, 3600.0,
            description="运行中任务无心跳多久判僵尸（秒）；0 = 不判",
            validator=non_negative(_TASKS_NON_NEGATIVE)),
        "log-limit": Field(
            "tasks_log_limit", INT, 200,
            description="每个任务保留的日志条数；0 = 不保留",
            validator=non_negative(_TASKS_NON_NEGATIVE)),
        "product-ttl": Field(
            "tasks_product_ttl", FLOAT, 86400.0,
            description="普通任务产物的保留秒数；0 = 不自动过期",
            validator=non_negative(_TASKS_NON_NEGATIVE)),
        "web-product-ttl": Field(
            "tasks_web_product_ttl", FLOAT, 7200.0,
            description="网页导出产物的保留秒数；0 = 不自动过期",
            validator=non_negative(_TASKS_NON_NEGATIVE)),
        "product-max-size": Field(
            "tasks_product_max_size", INT, 2147483648,
            description="产物总量上限（字节）；0 = 不限",
            validator=non_negative(_TASKS_NON_NEGATIVE)),
        "orphan-grace": Field(
            "tasks_orphan_grace", FLOAT, 3600.0,
            description="无索引归属的产物目录宽限秒数",
            validator=non_negative(_TASKS_NON_NEGATIVE)),
        "sweep-interval": Field(
            "tasks_sweep_interval", FLOAT, 600.0,
            description="后台清理周期（秒）；0 = 不启动后台清理",
            validator=non_negative(_TASKS_NON_NEGATIVE)),
    },

    # -------- 类型检查 -------- #
    "type": {
        "mode": Field("type_mode", STR, "productive",
                      description="类型检查模式：trace（全量运行时检查 +"
                                  " 记录并继续）/ debug（关键模块 + 即抛）"
                                  " / productive（默认，仅外部边界校验）"
                                  " / optimized（全部关闭）；"
                                  "hook 安装早于配置装配，改模式请用"
                                  " -Dtype.mode= 或环境变量 READER_TYPE_MODE",
                      validator=type_mode_value),
        "strict": Field("type_strict", BOOL, False,
                        description="外部边界校验失败是否抛错"
                                    "（默认只告警记录，不中断）"),
    },
}


# =========================================================================== #
# 扁平视图
# =========================================================================== #

def _iter_all_fields(table: dict, prefix: tuple[str, ...] = ()):
    for k, v in table.items():
        if isinstance(v, dict):
            yield from _iter_all_fields(v, prefix + (k,))
        else:
            yield prefix + (k,), v


ALL_FIELDS: tuple[tuple[tuple[str, ...], Field], ...] = tuple(
    _iter_all_fields(FIELDS)
)

FIELD_BY_PATH: dict[tuple[str, ...], Field] = dict(ALL_FIELDS)
FIELD_BY_NAME: dict[str, Field] = {f.name: f for _, f in ALL_FIELDS}


_MISSING = object()


def _lookup_nested(data: dict, path: tuple[str, ...]) -> Any:
    """按 path 从嵌套 dict 取值；缺失返回 ``_MISSING``。

    与 ``data.get(k)`` 的区别：显式写入 ``None`` 也视为"命中"（返回 None）。
    """
    cur: Any = data
    for seg in path:
        if not isinstance(cur, dict) or seg not in cur:
            return _MISSING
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
    "Field", "FIELDS", "ALL_FIELDS", "FIELD_BY_PATH", "FIELD_BY_NAME",
    "split_key",
]
