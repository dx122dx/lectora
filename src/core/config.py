# -*- coding: utf-8 -*-
"""全应用配置：字段元数据 + 装配 + 读写 + 数据源/导出格式模型。

配置的读写与装配放在同一入口：拆成两个文件只会带来循环 import。

FIELDS 用**嵌套字典**表达层级（结构即层级）：
    FIELDS = {"plugin": {"trusted": Field(...)}}

每个叶子是一个 ``Field``，只描述该配置项的元数据（属性名 / 类型 /
默认值…）。``ALL_FIELDS`` 是预计算的 ``((key_path, Field), ...)`` 扁平
视图。

引导键（不在 FIELDS 里，只能经 ``-D`` 传入；见 docs/config.md）：
    - ``root``：项目根目录
    - ``data``：data 目录（要在它确定后才能找到 ``data/config.json``）
    - ``type.mode`` / ``type.strict``：必须早于 src 子模块加载与 hook 安装

配置优先级（见 docs/config.md）：
    -cKEY=VALUE  >  --config FILE  >  data/config.json  >  内置默认
                     ↑ 存在时忽略 data/config.json

目录：
    data/config.json              默认配置
    data/sources.json             数据源
    data/exports.json             导出格式
    data/lock/plugin-lock.json    插件信任
    data/lock/pipeline-*.json     placeholder pipeline
    data/plugins/<ns>/config.json           插件配置（plugins config get/set）
    data/plugins/<ns>/contributions.json    本地贡献声明（脚本追加的数据型条目）
    assets/cache/images/          远程图片缓存
    assets/local/sources/         每源数据（constants 等）
    assets/local/plugins/         插件级运行期数据（域名缓存等，可重建）
    assets/local/modules/         模块级数据（分包缓存等）

落盘判据 —— **data vs assets**：
    data   只由**主体**（本进程）管理，是明确的、重要的、**不可重建**的文件
           （配置、贡献声明、信任表）；丢了就是丢了。
    assets 由缓存 / 插件 / 模块多方管理的资源，可能较大但非必须（删了可重建）。
按这条判据选落点：**用户意图放 data，运行期产物放 assets**。
"""
from __future__ import annotations

import copy
import difflib
import json
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, NotRequired, Optional, TypedDict

from dotty_dict import dotty

from .identifier import BUILTIN_NAMESPACE, Identifier

# =========================================================================== #
# 错误类型
# =========================================================================== #

class ConfigError(Exception):
    """配置文件存在但无法解析。"""

    def __init__(self, message: str, *,
                 path: Optional[Path] = None) -> None:
        super().__init__(message)
        self.path = path


class SourceConfigError(ConfigError):
    """sources.json 配置错误。"""


class FormatConfigError(ConfigError):
    """exportConfig.json 配置错误。"""


# =========================================================================== #
# Field
# =========================================================================== #

@dataclass(frozen=True)
class Field:
    """单个配置项的元数据。

    不含 key 字段——key 由它在 FIELDS 里的位置（路径）决定。
    """

    name: str                      # Python 属性名，如 "plugin_trusted"
    type: str                      # path / path_list / path_optional /
                                   #   str / int / float / bool / json
    default: Any = None
    relative: bool = False         # path 类字段相对 project_root 解析
    description: str = ""


# =========================================================================== #
# Web 权限组（server.auth.groups）
# =========================================================================== #

AUTH_GROUP_TYPES = ("required", "default", "optional")
"""权限组的勾选语义：required 必选 / default 默认勾选 / optional 默认不勾。"""

ASKING_CODE_MAX_LEN = 64
"""人工核对码位数上限（``server.auth.asking-code.length``）。

核对码要人工手敲比对，位数本就不可能很长；离谱的值还会让前端按位数分配
内存（例如 1145141919810 会让 `new Uint8Array(n)` 直接抛 RangeError，
表现为「授权面板打开但权限组空白」）。配置层直接拒绝，服务端与前端各自
再兜一道。"""


class AuthGroupSpec(TypedDict):
    """单个权限组（``server.auth.groups.<组名>``）的已知键契约。

    ``permission`` 是 gitignore 风格**通配符**模式列表（不是"前缀"）：
    ``*`` 不跨 ``/``、``**`` 跨、``?`` 单字符；普通路径按目录语义命中其后代。
    """
    label: str
    permission: list[str]
    type: str


# 内置默认组（config.json 未定义 server.auth.groups 时使用；定义了则整体覆盖）。
DEFAULT_AUTH_GROUPS: dict[str, AuthGroupSpec] = {
    # 基本管理组：查看 / 测试 / 撤销**自己**的 token（`@self` 模式天然锁死
    # 到调用者自身，拿不到别人的 token）。required = 任何授权都包含。
    "manage": {
        "label": "授权管理",
        "permission": ["get://security/tokens/*/@self"],
        "type": "required",
    },
    "content": {
        "label": "阅读正文与目录",
        "permission": ["get://content/**", "library://content/**"],
        "type": "default",
    },
    "assets": {
        "label": "读取图片等资源（assets/）",
        "permission": ["get://assets/**", "url-bases://assets/**"],
        "type": "default",
    },
    "config": {
        "label": "读取运行配置（导出格式等）",
        "permission": ["get://config/**", "get://contribution/all/**",
                       "get://fonts/**"],
        "type": "default",
    },
    "load": {
        "label": "查询占位符章节的加载状态",
        "permission": ["get://task/item/placeholder/**"],
        "type": "default",
    },
    "export": {
        "label": "创建并查询导出任务（产物写 tasks/product/）",
        "permission": ["get://task/new/export/**",
                       "get://task/item/export/**"],
        "type": "default",
    },
}


def normalize_auth_groups(raw: Any) -> dict[str, AuthGroupSpec]:
    """校验并归一 ``server.auth.groups``；非法即 ``ValueError``（早失败）。

    - 组名（键）即 id，保持配置顺序（dict 有序），前端按此顺序渲染；
    - ``label`` 非空；``permission`` 是非空字符串数组（通配符原文保留）；
    - ``type`` 必须是 required / default / optional 之一。
    """
    if not isinstance(raw, dict) or not raw:
        raise ValueError(
            "server.auth.groups 必须是非空对象："
            '{"<组名>": {"label": "...", "permission": ["..."], '
            '"type": "required|default|optional"}}')
    from ..typecheck import check_meta

    out: dict[str, AuthGroupSpec] = {}
    for gid, spec in raw.items():
        where = f"server.auth.groups.{gid}"
        if not isinstance(spec, dict):
            raise ValueError(f"{where} 必须是对象")
        check_meta(spec, AuthGroupSpec, where=where)
        label = str(spec.get("label") or "").strip()
        if not label:
            raise ValueError(f"{where}.label 不能为空")
        perms = spec.get("permission")
        if (not isinstance(perms, list) or not perms
                or not all(isinstance(p, str) and p.strip() for p in perms)):
            raise ValueError(f"{where}.permission 必须是非空字符串数组")
        gtype = str(spec.get("type") or "").strip()
        if gtype not in AUTH_GROUP_TYPES:
            raise ValueError(
                f"{where}.type 必须是 {'/'.join(AUTH_GROUP_TYPES)} 之一")
        out[str(gid)] = {
            "label": label,
            "permission": [p.strip() for p in perms],
            "type": gtype,
        }
    return out


# =========================================================================== #
# FIELDS（嵌套结构）
# =========================================================================== #

FIELDS: dict[str, Any] = {
    # -------- 路径 -------- #
    "content": Field("content_dir", "path", "content",
                     relative=True,
                     description="章节库根目录（VFS 根）"),
    "assets": Field("assets_dir", "path", "assets",
                    relative=True,
                    description="资源缓存根目录"),
    "sources": Field("sources_files", "path_list", ["data/sources.json"],
                     relative=True,
                     description="数据源配置文件（os.pathsep 分隔）"),
    "export-config": Field("export_config_files", "path_list",
                           ["data/exports.json"],
                           relative=True,
                           description="导出格式配置文件（os.pathsep 分隔）"),
    "overrides": Field("overrides_dir", "path", "data/overrides",
                       relative=True,
                       description="覆盖表目录（*.json 合并；"
                                   "source / export / pipeline）"),

    # -------- 插件 -------- #
    "plugins": Field("plugins_dir", "path", "plugins",
                     relative=True,
                     description="插件目录"),
    "plugin": {
        "enabled": Field("plugin_enabled", "bool", True,
                         description="是否加载插件"),
        "trusted": Field("plugin_trusted", "bool", False,
                         description="跳过插件首次信任询问"
                                     "（用于 CI / 可信环境）"),
        "strict": Field("plugin_strict", "bool", False,
                        description="插件加载失败是否终止"),
    },

    # -------- 日志 -------- #
    "log": {
        "level": Field("log_level", "str", "INFO",
                       description="日志级别：DEBUG / INFO / WARNING / "
                                   "ERROR / CRITICAL；"
                                   "支持分模块 a=LVL,b=LVL"),
        "file": Field("log_file", "path_optional", None,
                      relative=True,
                      description="额外写入的日志文件"
                                  "（DEBUG 全量、含日期）；留空 = 不写"),
        "stream": Field("log_stream", "str", "stdout",
                        description="日志与进度条的输出流："
                                    "stdout（默认，2> 重定向后仍可见）"
                                    " / stderr"),
    },

    # -------- 网络 / 服务 -------- #
    "server": {
        "host": Field("server_host", "str", "127.0.0.1",
                      description="browse 服务默认监听地址"),
        "port": Field("server_port", "int", 8000,
                      description="browse 服务默认监听端口"),
        # 网页授权（权限组 / cookie 有效期）
        "auth": {
            "cookie-days": Field(
                "server_auth_cookie_days", "int", 30,
                description="浏览器授权 cookie 的有效天数；"
                            "0 = 会话级（关浏览器即失效）；"
                            "token-max-ttl 生效时改由它决定 cookie 存活"),
            "token-ttl": Field(
                "server_auth_token_ttl", "int", 86400,
                description="browse token 单次有效期（秒）：页面会自动续期，"
                            "默认 86400 = 24 小时；"
                            "0 = 不过期"),
            "token-max-ttl": Field(
                "server_auth_token_max_ttl", "int", 2592000,
                description="token 续期的绝对上限（自签发起算的秒数）："
                            "默认 2592000 = 30 天；0 = 不限制"),
            "groups": Field(
                "server_auth_groups", "json", DEFAULT_AUTH_GROUPS,
                description="网页可申请的权限组：组名 → {label, permission[]"
                            "（通配符）, type: required|default|optional}；"
                            "配置后整体覆盖内置默认"),
            "asking-code": {
                "length": Field(
                    "server_auth_asking_code_length", "int", 6,
                    description="网页授权的人工核对码位数：0 = 不使用核对码"
                                "（退回 y/N 确认），正数 = N 位数字；负数非法"),
                "shown-in-console": Field(
                    "server_auth_asking_code_shown_in_console", "bool", True,
                    description="是否把核对码打印到服务端控制台"
                                "（浏览器窗口始终显示核对码）"),
            },
        },
    },

    # -------- 导出 -------- #
    "export": {
        "warm-images": Field("export_warm_images", "bool", True,
                             description="导出时预热图片"
                                         "（下载到本地缓存）"),
    },

    # -------- 任务 -------- #
    "tasks": {
        "dir": Field("tasks_dir", "path", "tasks",
                     relative=True,
                     description="任务工作/产物根目录（temp 与 product 两区）"),
        "task-ttl": Field(
            "tasks_task_ttl", "float", 1800.0,
            description="无产物结束态任务在内存表保留的秒数；0 = 不自动回收"),
        "max-tasks": Field(
            "tasks_max_tasks", "int", 200,
            description="无产物结束态任务的表容量；0 = 不限"),
        "stale-after": Field(
            "tasks_stale_after", "float", 3600.0,
            description="运行中任务无心跳多久判僵尸（秒）；0 = 不判"),
        "log-limit": Field(
            "tasks_log_limit", "int", 200,
            description="每个任务保留的日志条数；0 = 不保留"),
        "product-ttl": Field(
            "tasks_product_ttl", "float", 86400.0,
            description="普通任务产物的保留秒数；0 = 不自动过期"),
        "web-product-ttl": Field(
            "tasks_web_product_ttl", "float", 7200.0,
            description="网页导出产物的保留秒数；0 = 不自动过期"),
        "product-max-size": Field(
            "tasks_product_max_size", "int", 2147483648,
            description="产物总量上限（字节）；0 = 不限"),
        "orphan-grace": Field(
            "tasks_orphan_grace", "float", 3600.0,
            description="无索引归属的产物目录宽限秒数"),
        "sweep-interval": Field(
            "tasks_sweep_interval", "float", 600.0,
            description="后台清理周期（秒）；0 = 不启动后台清理"),
    },

    # -------- 类型检查 -------- #
    "type": {
        "mode": Field("type_mode", "str", "productive",
                      description="类型检查模式：trace（全量运行时检查 +"
                                  " 记录并继续）/ debug（关键模块 + 即抛）"
                                  " / productive（默认，仅外部边界校验）"
                                  " / optimized（全部关闭）；"
                                  "hook 安装早于配置装配，改模式请用"
                                  " -Dtype.mode= 或环境变量 READER_TYPE_MODE"),
        "strict": Field("type_strict", "bool", False,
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


# =========================================================================== #
# 值转换
# =========================================================================== #

def _to_path(raw: Any, root: Path, relative: bool) -> Path:
    if isinstance(raw, Path):
        p = raw
    else:
        s = str(raw or "").strip()
        if not s:
            raise ValueError("路径不能为空")
        p = Path(s)
    if not p.is_absolute() and relative:
        p = root / p
    return p.expanduser().resolve()


def _to_path_list(raw: Any, root: Path, relative: bool) -> list[Path]:
    if isinstance(raw, Path):
        items: list[Any] = [raw]
    elif isinstance(raw, str):
        items = raw.split(os.pathsep)
    elif isinstance(raw, (list, tuple)):
        items = list(raw)
    else:
        raise ValueError(
            f"path_list 需要字符串或列表，得到 {type(raw).__name__}")

    out: list[Path] = []
    for item in items:
        s = str(item or "").strip()
        if s:
            out.append(_to_path(s, root, relative))
    return out


def _to_json(raw: Any) -> Any:
    """json 类型字段：dict / list 深拷贝；字符串按 JSON 解析（兼容 -c 覆盖）。"""
    if isinstance(raw, (dict, list)):
        return copy.deepcopy(raw)
    s = str(raw or "").strip()
    if not s:
        return {}
    try:
        return json.loads(s)
    except json.JSONDecodeError as e:
        raise ValueError(f"需要 JSON 文本：{e.msg}") from e


def _coerce(f: Field, raw: Any, root: Path) -> Any:
    if f.type == "path":
        return _to_path(raw, root, f.relative)
    if f.type == "path_optional":
        s = str(raw or "").strip()
        if not s:
            return None
        return _to_path(raw, root, f.relative)
    if f.type == "path_list":
        return _to_path_list(raw, root, f.relative)
    if f.type == "json":
        return _to_json(raw)
    if f.type == "int":
        try:
            return int(raw)
        except (TypeError, ValueError) as e:
            raise ValueError(f"需要整数，得到 {raw!r}") from e
    if f.type == "float":
        try:
            return float(raw)
        except (TypeError, ValueError) as e:
            raise ValueError(f"需要数字，得到 {raw!r}") from e
    if f.type == "bool":
        if isinstance(raw, bool):
            return raw
        return str(raw).strip().lower() in ("1", "true", "yes", "on")
    return str(raw) if raw is not None else ""


# =========================================================================== #
# JSON 读取
# =========================================================================== #

def read_json(path: str | Path) -> dict:
    """读取 JSON 文件为 dict。

    - 空文件 → ``{}``（宽容；用户可能刚创建了空文件）
    - 顶层非 dict / 非法 JSON / 无法解码 / 读失败 → ``ConfigError``
    - BOM 兼容（utf-8-sig）；非 UTF-8 尝试 gb18030
    """
    p = Path(path)

    try:
        data = p.read_bytes()
    except OSError as e:
        raise ConfigError(f"无法读取 {p}: {e}", path=p) from e

    if not data:
        return {}

    text: Optional[str] = None
    last_err: Optional[Exception] = None
    for enc in ("utf-8-sig", "gb18030", "utf-16"):
        try:
            text = data.decode(enc)
            break
        except (UnicodeDecodeError, LookupError) as e:
            last_err = e
    if text is None:
        raise ConfigError(
            f"{p.name} 无法解码为文本"
            f"（尝试过 utf-8-sig / gb18030 / utf-16）：{last_err}",
            path=p,
        )

    try:
        raw = json.loads(text)
    except json.JSONDecodeError as e:
        raise ConfigError(
            f"{p.name} 不是合法的 JSON：{e.msg}"
            f"（第 {e.lineno} 行第 {e.colno} 列）",
            path=p,
        ) from e

    if not isinstance(raw, dict):
        raise ConfigError(
            f"{p.name} 顶层必须是对象，实际是 {type(raw).__name__}",
            path=p,
        )
    return raw


def write_json_atomic(path: str | Path, data: Any) -> None:
    """原子写 JSON 文件。

    步骤：同目录创建 ``.tmp`` → 写入 → ``os.replace`` 到目标。
    失败时清理临时文件。同目录保证同盘（Windows ``os.replace`` 需同盘）。
    """
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)

    tmp_path: Optional[str] = None
    try:
        fd, tmp = tempfile.mkstemp(
            prefix=p.name + ".",
            suffix=".tmp",
            dir=str(p.parent),
        )
        tmp_path = tmp
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.replace(tmp, p)
        tmp_path = None
    finally:
        if tmp_path is not None:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def deep_merge(base: dict, patch: dict) -> dict:
    """递归合并两个 dict。

    - dict + dict → 递归合并
    - 其它情况   → patch 覆盖 base
    - 不修改 base / patch
    """
    out = dict(base)
    for k, v in patch.items():
        cur = out.get(k)
        if isinstance(cur, dict) and isinstance(v, dict):
            out[k] = deep_merge(cur, v)
        else:
            out[k] = v
    return out


# =========================================================================== #
# 通用解码 / 解析
# =========================================================================== #

def read_text_smart(name: str, data: bytes) -> str:
    """把字节流解码为文本（utf-8-sig / utf-16 / gb18030 依次尝试）。"""
    if not data:
        return ""
    last_err: Optional[Exception] = None
    for enc in ("utf-8-sig", "utf-16", "gb18030"):
        try:
            return data.decode(enc)
        except (UnicodeDecodeError, LookupError) as e:
            last_err = e
    raise ValueError(
        f"{name} 无法解码为文本（尝试过 utf-8-sig / utf-16 / gb18030）："
        f"{last_err}"
    )


def parse_json_list(name: str, text: str, *, kind: str,
                    path: Optional[Path] = None,
                    schema: Any = None) -> list[dict]:
    try:
        raw = json.loads(text)
    except json.JSONDecodeError as e:
        raise ConfigError(
            f"{name} 不是合法的 JSON：{e.msg}"
            f"（第 {e.lineno} 行第 {e.colno} 列）",
            path=path,
        ) from e

    if not isinstance(raw, list):
        raise ConfigError(
            f"{name} 顶层必须是数组，实际是 {type(raw).__name__}", path=path)

    from ..typecheck import check_meta

    for i, item in enumerate(raw, start=1):
        if not isinstance(item, dict):
            raise ConfigError(
                f"{name} 第 {i} 项必须是对象，实际是 {type(item).__name__}",
                path=path,
            )
        if schema is not None:
            check_meta(item, schema, where=f"{name}#{i}")
        item_id = item.get("id")
        if not item_id:
            raise ConfigError(
                f"{name} 第 {i} 项缺少 id 字段"
                f"（旧字段 name 不再作标识：把 \"name\" 改成 \"id\"；"
                f"人读名另写在 \"name\"，可省）", path=path)
        if kind == "导出格式":
            pipeline = item.get("pipeline")
            if pipeline is not None and not isinstance(pipeline, list):
                raise ConfigError(
                    f"{name} 第 {i} 项（{item_id}）pipeline 必须是数组",
                    path=path)
    return raw


def _read_text_smart(p: Path) -> str:
    return read_text_smart(p.name, p.read_bytes())


def _load_json_list(p: Path, *, kind: str,
                    schema: Any = None) -> list[dict]:
    try:
        data = p.read_bytes()
    except OSError as e:
        raise ConfigError(f"无法读取 {p}: {e}", path=p) from e
    try:
        text = read_text_smart(p.name, data)
    except ValueError as e:
        raise ConfigError(f"{p.name} 无法解码为文本：{e}", path=p) from e
    return parse_json_list(p.name, text, kind=kind, path=p, schema=schema)


def _as_path_list(files) -> list[Path]:
    if isinstance(files, (str, Path)):
        return [Path(files)]
    return [Path(f) for f in files]


# =========================================================================== #
# 外部 JSON 文档契约（TypedDict）
# =========================================================================== #
#
# 这些文档来自 data/ 下的配置文件，可能携带未知键（plugin 扩展、未来字段），
# 因此**不**用 trycast（拒绝未知键），而用 :func:`src.typecheck.check_meta`
# 做「已知键宽容」校验。字段仍存 ``dict[str, Any]`` / ``list[dict]``，契约只
# 作文档 + 已知键校验。

class MethodSpec(TypedDict, total=False):
    """sources.json 里 ``method`` 的已知键。"""

    type: str
    params: dict[str, Any]


class PipelineStepDef(TypedDict, total=False):
    """pipeline 单步（归一化后的形态：``{"module", "params"}``）。"""

    module: str
    params: dict[str, Any]


# pipeline 单步的**原始形态**（归一化前）：模块名字符串，或任意 dict 步骤。
# 边界校验发生在 ``normalize_pipeline`` 之前，故契约只要求「list[str | dict]」，
# 真正的结构校验由归一化逻辑负责（非法步会抛 ConfigError）。
PipelineStepRaw = str | dict[str, Any]


class SourceItem(TypedDict):
    """sources.json 的单条数据源：**``id`` + ``name`` + ``description``**。

    - ``id``：唯一标识，与模块引用 / 导出格式同一套命名（可写 ``ns:bare``；裸名
      按 ``namespace`` 补齐）；
    - ``name``：**供人读取**的名字（如书名「明朝败家子」），可省（缺省展示回落 id）；
    - ``description``：一句话说明（**不放名称** —— 名称去 ``name``）。
    """

    id: str                                     # 必填；ns:bare
    name: NotRequired[str]                      # 人读名（可省）
    description: NotRequired[str]
    path: NotRequired[str]
    method: NotRequired[MethodSpec]
    pipeline: NotRequired[list[PipelineStepRaw]]
    parallel: NotRequired[bool]
    default: NotRequired[bool]
    namespace: NotRequired[str]


class FormatItem(TypedDict):
    """exports.json 的单条导出格式：**``id`` + ``name`` + ``description``**。

    ``id`` 与数据源 / 模块引用同一套命名（``ns:bare``）：写 ``builtin:docx``；
    裸名按 ``builtin`` 解析（读入后统一归一成 ``ns:bare``，见
    :func:`normalize_formats`）。``name`` 是人读名（可省），``description`` 是说明。
    """

    id: str                                     # 必填；ns:bare
    name: NotRequired[str]                      # 人读名（可省）
    description: NotRequired[str]
    pipeline: NotRequired[list[PipelineStepRaw]]


class ConfigRaw(TypedDict, total=False):
    """data/config.json 顶层结构的已知键（其余键放行）。"""

    plugins: str                  # plugins_dir：路径字符串（见 docs/config.md）
    overrides: str                # overrides_dir：覆盖表目录（默认 data/overrides）
    plugin: dict[str, Any]
    log: dict[str, Any]
    server: dict[str, Any]
    export: dict[str, Any]
    tasks: dict[str, Any]         # tasks.dir + 生命周期策略
    type: dict[str, Any]


# =========================================================================== #
# 数据源模型
# =========================================================================== #

@dataclass
class SourceInfo:
    #: 标识的裸名部分（``id`` 的本地部分，见 :attr:`identifier`）。
    id: str
    #: **供人读取**的名字（可空 —— 例如还不知道书名的数据源）；展示层回落 ``id``。
    name: str = ""
    description: str = ""
    path: str = "."
    method: dict[str, object] = field(default_factory=dict)
    pipeline: Optional[list] = None
    parallel: Optional[bool] = None
    default: bool = True
    namespace: str = "builtin"

    @property
    def identifier(self) -> Identifier:
        return Identifier(self.namespace, self.id)

    @property
    def qualified_name(self) -> str:
        return self.identifier.qualified

    @property
    def type(self) -> str:
        return str(self.method.get("type") or "")

    @property
    def params(self) -> dict[str, object]:
        p = self.method.get("params")
        if isinstance(p, dict):
            return dict(p)
        return {k: v for k, v in self.method.items() if k != "type"}

    def local_root(self, content_dir: Path) -> Path:
        if self.path in ("", "."):
            return content_dir
        return content_dir / self.path

    def index_file(self, content_dir: Path) -> Path:
        return self.local_root(content_dir) / "_index.md"


def source_from_item(item: dict, *,
                     namespace: str = BUILTIN_NAMESPACE) -> SourceInfo:
    """把 sources.json 里的一项转成 ``SourceInfo``。

    - ``id`` 可写 ``ns:bare``（与模块引用 / 导出格式同一套命名）：里面带 ``:``
      时以它为准，否则用默认 ``namespace``（本地配置 = builtin，插件配置 =
      插件命名空间）；
    - ``name`` 是**人读名**（如书名），原样带过来、不参与解析；
    - pipeline 里的 str 项在此归一化为 ``{"module": ..., "params": {}}``，
      后续代码永远看到 dict。
    """
    from ..module.pipeline import normalize_pipeline

    raw_id = str(item.get("id") or "").strip()
    if not raw_id:
        # 不拿 name 兜底：静默接受会让缺 id 表现为「数据源全没了」
        legacy = str(item.get("name") or "").strip()
        hint = "（旧字段 name 不再作标识）" if legacy else ""
        raise SourceConfigError(
            f"数据源缺少 id{hint}：把 \"name\" 改成 \"id\"；人读名另写在 "
            f"\"name\"（可省）")
    try:
        ident = Identifier.parse(raw_id, default_namespace=namespace)
    except ValueError as e:
        raise SourceConfigError(
            f"数据源 id 非法：{raw_id!r}（{e}）") from e

    method_raw = item.get("method")
    method: dict[str, object] = (
        method_raw if isinstance(method_raw, dict) else {})

    pipeline_raw = item.get("pipeline")
    pipeline: Optional[list] = None
    if isinstance(pipeline_raw, list):
        pipeline = normalize_pipeline(pipeline_raw)

    # 布尔解析与 _coerce 同口径：裸 bool("false") == True 会把开关反着开
    def _as_bool(v: Any) -> bool:
        return (v if isinstance(v, bool)
                else str(v).strip().lower() in ("1", "true", "yes", "on"))

    parallel: Optional[bool] = None
    if "parallel" in item:
        parallel = _as_bool(item.get("parallel"))

    return SourceInfo(
        id=ident.name,
        name=str(item.get("name") or "").strip(),
        description=str(item.get("description", "")),
        path=str(item.get("path", ".")),
        method=method,
        pipeline=pipeline,
        parallel=parallel,
        default=_as_bool(item.get("default", True)),
        namespace=ident.namespace,
    )


# =========================================================================== #
# 加载器
# =========================================================================== #

def load_sources(sources_files) -> list[SourceInfo]:
    out: list[SourceInfo] = []
    for p in _as_path_list(sources_files):
        if not p.is_file():
            continue
        try:
            raw = _load_json_list(p, kind="数据源", schema=SourceItem)
            out.extend(source_from_item(item) for item in raw)
        except ConfigError as e:
            raise SourceConfigError(str(e), path=p) from e
    return out


def normalize_formats(items: list[dict], *,
                      namespace: str = BUILTIN_NAMESPACE) -> list[dict]:
    """归一导出格式：``id`` → ``ns:bare``，``pipeline`` str 项 → dict。

    与数据源同一套命名（``Identifier``）：裸名按 ``namespace`` 补齐（本地
    配置 = ``builtin``，插件配置 = 插件命名空间）；非法 id 早失败。返回**新**
    dict（不改调用方数据）。``name``（人读名）与 ``description`` 原样带过。
    """
    from ..module.pipeline import normalize_pipeline

    out: list[dict] = []
    for item in items:
        if not isinstance(item, dict):
            raise ConfigError(f"导出格式项必须是对象：{item!r}")
        raw_id = str(item.get("id") or "").strip()
        if not raw_id:
            raise ConfigError(
                "导出格式缺少 id（旧字段 name 不再作标识）：把 \"name\" 改成 "
                "\"id\"；人读名另写在 \"name\"（可省）")
        try:
            ident = Identifier.parse(raw_id, default_namespace=namespace)
        except ValueError as e:
            raise ConfigError(f"导出格式 id 非法：{raw_id!r}（{e}）") from e
        fmt = dict(item)
        fmt["id"] = ident.qualified
        pl = fmt.get("pipeline")
        if isinstance(pl, list):
            fmt["pipeline"] = normalize_pipeline(pl)
        out.append(fmt)
    return out


def load_formats(config_files, *,
                 namespace: str = BUILTIN_NAMESPACE) -> list[dict]:
    """读导出格式：``id`` 归一成 ``ns:bare``，pipeline 归一成 dict 列表。"""
    out: list[dict] = []
    for p in _as_path_list(config_files):
        if not p.is_file():
            continue
        try:
            raw = _load_json_list(p, kind="导出格式", schema=FormatItem)
            out.extend(normalize_formats(raw, namespace=namespace))
        except ConfigError as e:
            raise FormatConfigError(str(e), path=p) from e
    return out


def format_identifier(fmt: dict) -> Identifier:
    """格式的命名标识（``id`` 的 ``ns:bare``；裸名按 ``builtin``）。"""
    return Identifier.parse(str(fmt.get("id") or ""),
                            default_namespace=BUILTIN_NAMESPACE)


def find_format(formats: list[dict], fmt_name: str) -> Optional[dict]:
    """按 ``ns:bare`` 查找（裸名按 ``builtin`` 补齐）；未找到 → ``None``。"""
    try:
        want = Identifier.parse(str(fmt_name or ""),
                                default_namespace=BUILTIN_NAMESPACE)
    except ValueError:
        return None
    for f in formats:
        try:
            if format_identifier(f) == want:
                return f
        except ValueError:          # 名字非法的项跳过（读入时已拦）
            continue
    return None


# =========================================================================== #
# 装配
# =========================================================================== #

def load_config(
    *,
    cli_overrides: Optional[dict[str, str]] = None,
    config_file: Optional[str | Path] = None,
    data_dir: Optional[str | Path] = None,
) -> dict:
    """按优先级加载配置，返回合并后的普通 dict。

    优先级（从低到高）：
        1. ``data_dir/config.json``（仅当 ``config_file`` 未指定时）
        2. ``config_file``（指定时完全替代上一个来源）
        3. ``cli_overrides``（``-cKEY=VALUE`` 形式，字典键支持 ``.`` 嵌套）
    """
    merged: dict = {}

    if config_file is None and data_dir is not None:
        default_cfg = Path(data_dir) / "config.json"
        if default_cfg.is_file():
            merged = deep_merge(merged, read_json(default_cfg))

    if config_file is not None:
        merged = deep_merge(merged, read_json(config_file))

    if cli_overrides:
        d = dotty(merged)
        for k, v in cli_overrides.items():
            d[k] = v
        merged = d.to_dict()

    # 外部文档边界校验（已知键宽容，未知键放行；失败只记录、不改数据）
    from ..typecheck import check_meta
    check_meta(merged, ConfigRaw, where="config.json")

    return merged


# =========================================================================== #
# 特殊 key（引导）
# =========================================================================== #

_ROOT_KEY = "root"
_DATA_KEY = "data"

#: 引导键：只有 ``-D`` 能传（``cli/_reserved.py`` 的剥离阶段就把它们排除在
#: ``-c`` 之外——不认识、交 argparse 报错）。``type.mode`` / ``type.strict``
#: 必须早于 hook 安装点（``src/__init__.py``），取值与 ``typecheck`` 一致。
_BOOT_KEYS = (_ROOT_KEY, _DATA_KEY, "type.mode", "type.strict")


# =========================================================================== #
# AppConfig
# =========================================================================== #

class AppConfig:
    """全应用配置。

    构造流程：
        1. 确定 project_root（root）
        2. 确定 data_dir（data）—— 需要它来定位 data/config.json
        3. ``load_config``：从 data/config.json / --config 读，应用 -c 覆盖
        4. 逐字段 setattr（跳过 root / data，已在 1/2 处理）
    """

    # 动态属性（由 __init__ 填入）
    project_root: Path
    data_dir: Path
    content_dir: Path
    tasks_dir: Path
    tasks_task_ttl: float
    tasks_max_tasks: int
    tasks_stale_after: float
    tasks_log_limit: int
    tasks_product_ttl: float
    tasks_web_product_ttl: float
    tasks_product_max_size: int
    tasks_orphan_grace: float
    tasks_sweep_interval: float
    assets_dir: Path
    sources_files: list[Path]
    export_config_files: list[Path]
    overrides_dir: Path
    plugins_dir: Path
    plugin_enabled: bool
    plugin_trusted: bool
    plugin_strict: bool
    log_level: str
    log_file: Optional[Path]
    log_stream: str
    server_host: str
    server_port: int
    server_auth_cookie_days: int
    server_auth_token_ttl: int
    server_auth_token_max_ttl: int
    server_auth_groups: dict
    server_auth_asking_code_length: int
    server_auth_asking_code_shown_in_console: bool
    export_warm_images: bool
    type_mode: str
    type_strict: bool

    def __init__(
        self,
        *,
        root: str | Path | None = None,
        overrides: Optional[dict[str, str]] = None,
        raw: Optional[dict] = None,
        config_file: str | Path | None = None,
    ) -> None:
        ov: dict[str, str] = dict(overrides or {})

        # 校验 key：接受引导键（只可能来自 -D）与 FIELDS 里的任意 path。
        # 引导键不在「可用」提示里列（CLI 层不剥离 -c 的引导键）。
        all_keys = [".".join(p) for p, _ in ALL_FIELDS]
        hint_keys = [k for k in all_keys if k not in _BOOT_KEYS]
        for k in ov:
            path = split_key(k)
            if not path:
                raise ValueError(
                    f"空的 -c 键：{k!r}"
                    f"（正确形式：-cKEY=VALUE）")
            if len(path) == 1 and path[0] in _BOOT_KEYS:
                continue
            if path not in FIELD_BY_PATH:
                sugg = difflib.get_close_matches(
                    k, hint_keys, n=3, cutoff=0.5)
                hint = (f"；是否想输入：{' 或 '.join(sugg)}"
                        if sugg else "")
                raise ValueError(
                    f"未知的 -c 键：{k}{hint}\n"
                    f"    可用：{', '.join(hint_keys)}")

        self.project_root = self._resolve_root(ov, root)

        self.data_dir = self._resolve_data_dir(ov)

        self._config_file: Optional[Path] = (
            Path(config_file).expanduser().resolve()
            if config_file is not None else None
        )
        if raw is None:
            raw = load_config(
                cli_overrides=ov,
                config_file=self._config_file,
                data_dir=self.data_dir,
            )

        tasks_raw = raw.get("tasks", _MISSING)
        if tasks_raw is not _MISSING and not isinstance(tasks_raw, dict):
            raise ValueError("tasks 必须是对象")

        for path, f in ALL_FIELDS:
            value = _lookup_nested(raw, path)
            if value is _MISSING:
                value = f.default
            try:
                setattr(self, f.name,
                        _coerce(f, value, self.project_root))
            except ValueError as e:
                dotted = ".".join(path)
                raise ValueError(f"-c{dotted} 无效：{e}") from e

        self.server_auth_cookie_days = max(
            0, int(self.server_auth_cookie_days))
        self.server_auth_token_ttl = int(self.server_auth_token_ttl)
        if self.server_auth_token_ttl < 0:
            raise ValueError(
                "server.auth.token-ttl 不能为负：0 = 不过期，"
                "正数 = 单次有效期秒数")
        self.server_auth_token_max_ttl = int(self.server_auth_token_max_ttl)
        if self.server_auth_token_max_ttl < 0:
            raise ValueError(
                "server.auth.token-max-ttl 不能为负：0 = 不限制，"
                "正数 = 续期绝对上限秒数")
        self.server_auth_asking_code_length = int(
            self.server_auth_asking_code_length)
        if self.server_auth_asking_code_length < 0:
            raise ValueError(
                "server.auth.asking-code.length 不能为负："
                "0 = 不使用核对码，正数 = 核对码位数")
        if self.server_auth_asking_code_length > ASKING_CODE_MAX_LEN:
            raise ValueError(
                "server.auth.asking-code.length 过大（上限 "
                f"{ASKING_CODE_MAX_LEN} 位）：核对码要人工手敲，"
                "这个位数不切实际")
        self.server_auth_asking_code_shown_in_console = bool(
            self.server_auth_asking_code_shown_in_console)
        self.server_auth_groups = normalize_auth_groups(self.server_auth_groups)

        for attr, key in (
            ("tasks_task_ttl", "tasks.task-ttl"),
            ("tasks_stale_after", "tasks.stale-after"),
            ("tasks_product_ttl", "tasks.product-ttl"),
            ("tasks_web_product_ttl", "tasks.web-product-ttl"),
            ("tasks_orphan_grace", "tasks.orphan-grace"),
            ("tasks_sweep_interval", "tasks.sweep-interval"),
            ("tasks_max_tasks", "tasks.max-tasks"),
            ("tasks_log_limit", "tasks.log-limit"),
            ("tasks_product_max_size", "tasks.product-max-size"),
        ):
            if getattr(self, attr) < 0:
                raise ValueError(
                    f"-c{key} 无效：不能为负（0 = 不自动执行 / 不限制）")

        # ---- 4.5) 类型检查模式 ----
        from ..typecheck import Mode, apply_config

        try:
            Mode.parse(self.type_mode)
        except ValueError as e:
            raise ValueError(f"-ctype.mode 无效：{e}") from e
        apply_config(self.type_mode, self.type_strict)

        # ---- 5) 缓存 ----
        self._plugin_registry = None
        self._sources: Optional[list[SourceInfo]] = None
        self._sources_error: Optional[ConfigError] = None
        self._formats: Optional[list[dict]] = None
        self._formats_error: Optional[ConfigError] = None
        self._vfs = None

    # ------------------------------------------------------------------ #
    # 引导辅助
    # ------------------------------------------------------------------ #

    def _resolve_root(self, ov: dict, root) -> Path:
        if _ROOT_KEY in ov:
            return _to_path(ov[_ROOT_KEY], Path.cwd(), False)
        if root is not None:
            return _to_path(root, Path.cwd(), False)
        return Path.cwd().expanduser().resolve()

    def _resolve_data_dir(self, ov: dict) -> Path:
        """确定 data_dir 用于定位 data/config.json。

        只接受 ``-Ddata=...`` 与内置默认（**不**从 data/config.json
        里读 data —— 那会形成引导循环）。
        """
        raw = ov.get(_DATA_KEY)
        if raw is not None:
            return _to_path(raw, self.project_root, True)
        return (self.project_root / "data").resolve()

    # ------------------------------------------------------------------ #
    # 工厂
    # ------------------------------------------------------------------ #

    @classmethod
    def from_root(cls, project_root: str | Path) -> "AppConfig":
        return cls(root=project_root)

    @classmethod
    def from_args(cls, args, default_root: str | Path) -> "AppConfig":
        overrides = getattr(args, "config_overrides", None) or {}
        config_file = getattr(args, "config_file", None)
        return cls(root=default_root, overrides=overrides,
                   config_file=config_file)

    # ------------------------------------------------------------------ #
    # 向后兼容
    # ------------------------------------------------------------------ #

    @property
    def paths(self) -> "AppConfig":
        return self

    @property
    def img_cache_dir(self) -> Path:
        """远程图片缓存根目录（K3 后）。"""
        return self.assets_dir / "cache" / "images"

    @property
    def lock_dir(self) -> Path:
        """data/lock/ 目录（K3 后）。"""
        return self.data_dir / "lock"

    @property
    def config_file(self) -> Optional[Path]:
        return self._config_file

    def __repr__(self) -> str:
        return f"AppConfig(root={self.project_root})"

    # ------------------------------------------------------------------ #
    # VFS
    # ------------------------------------------------------------------ #

    @property
    def vfs(self):
        if self._vfs is None:
            from ..content.vfs import VFS
            self._vfs = VFS(self.content_dir)
        return self._vfs

    # ------------------------------------------------------------------ #
    # 插件注册表
    # ------------------------------------------------------------------ #

    @property
    def plugin_registry(self):
        return self._plugin_registry

    @plugin_registry.setter
    def plugin_registry(self, value) -> None:
        self._plugin_registry = value
        self._sources = None
        self._sources_error = None
        self._formats = None
        self._formats_error = None

    # ------------------------------------------------------------------ #
    # sources
    # ------------------------------------------------------------------ #

    def sources(self) -> list[SourceInfo]:
        if self._sources is None:
            base: list[SourceInfo] = []
            try:
                base = load_sources(self.sources_files)
                self._sources_error = None
            except ConfigError as e:
                self._sources_error = e
            if self._plugin_registry is not None:
                base = base + list(self._plugin_registry.sources)
            self._sources = base
        return self._sources

    def sources_error(self) -> Optional[ConfigError]:
        self.sources()
        return self._sources_error

    def require_sources(self) -> list[SourceInfo]:
        err = self.sources_error()
        if err is not None:
            raise err
        return self.sources()

    # ------------------------------------------------------------------ #
    # formats
    # ------------------------------------------------------------------ #

    def formats(self) -> list[dict]:
        if self._formats is None:
            base: list[dict] = []
            try:
                base = load_formats(self.export_config_files)
                self._formats_error = None
            except ConfigError as e:
                self._formats_error = e
            if self._plugin_registry is not None:
                base = base + list(self._plugin_registry.formats)
            self._formats = base
        return self._formats

    def formats_error(self) -> Optional[ConfigError]:
        self.formats()
        return self._formats_error

    def require_formats(self) -> list[dict]:
        err = self.formats_error()
        if err is not None:
            raise err
        return self.formats()

    def find_format(self, name: str) -> Optional[dict]:
        return find_format(self.require_formats(), name)

    # ------------------------------------------------------------------ #
    # 重载
    # ------------------------------------------------------------------ #

    def reload(self) -> None:
        self._sources = None
        self._sources_error = None
        self._formats = None
        self._formats_error = None
        self._vfs = None


__all__ = [
    # 错误
    "ConfigError", "SourceConfigError", "FormatConfigError",
    # 字段
    "Field", "FIELDS", "ALL_FIELDS", "FIELD_BY_PATH", "FIELD_BY_NAME",
    "split_key",
    # 数据源 / 格式
    "SourceInfo", "source_from_item",
    "load_sources", "normalize_formats", "load_formats",
    "format_identifier", "find_format",
    # Web 权限组
    "AuthGroupSpec", "AUTH_GROUP_TYPES", "DEFAULT_AUTH_GROUPS",
    "normalize_auth_groups", "ASKING_CODE_MAX_LEN",
    # 外部 JSON 文档契约
    "ConfigRaw", "SourceItem", "MethodSpec",
    "FormatItem", "PipelineStepDef",
    # JSON 读写
    "read_json", "write_json_atomic", "deep_merge", "load_config",
    # 通用解码
    "read_text_smart", "parse_json_list",
    # 装配
    "AppConfig",
]