# -*- coding: utf-8 -*-
"""Web 浏览与导出服务器（标准库实现，零第三方依赖）。"""
from __future__ import annotations

import html as html_lib
import json
import mimetypes
import re
import threading
import time
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Optional, TypedDict, cast
from urllib.parse import parse_qs, quote, unquote, urlparse

from ..content.library import (ChildrenStream, Library, SearchHit,
                               SearchStream, TreeNode)
from ..core.config import ASKING_CODE_MAX_LEN, DEFAULT_AUTH_GROUPS
from ..core.console import (ask_code, ask_confirm, get_logger, markup_escape,
                            tree_marker)
from ..core.paths import is_contained, is_valid_filename, is_valid_rel_path
from ..core.types import ExportTarget
from ..module.module import ModuleView
from ..resource.types import (ERROR_CODE_BUSY, ERROR_CODE_INTERNAL,
                              ERROR_CODE_MALFORMED, ERROR_CODE_UNAUTHENTICATED,
                              ERROR_CODE_UNAUTHORIZED, ERROR_CODE_UNSUPPORTED,
                              Chapter, ErrorInfo)
from ..resource.uri import Parser, get_default_registry
from ..security import (RenewPolicy, TokenKind, TokenLike, TokenStr,
                        get_default_security)
from ..typecheck import check_meta, check_out, typecheck_enabled

_log = get_logger("webview")


# =========================================================================== #
# HTTP 边界契约（TypedDict）
# =========================================================================== #
#
# 入参用 :func:`..typecheck.check_meta`（已知键宽容，未知键放行）；出参错误用
# :func:`..typecheck.check_out`（固定契约，严格）。章节响应为热路径，出口
# ``Chapter`` 校验仅在 typecheck 模式（trace / debug）开启，避免拖慢首屏。

class ExportRequest(TypedDict, total=False):
    """``POST /api/export`` 请求体的已知键。"""

    targets: list[ExportTarget]
    format: str
    options: dict[str, Any]
    name: str


class AuthRequest(TypedDict, total=False):
    """``POST /api/auth/request`` 请求体的已知键。"""

    groups: list[str]
    code: str          # 6 位人工核对码（浏览器显示 / 终端手敲）
    client_id: str     # 询问分组键（前端每次页面加载生成；非授权因子）


class FormatField(TypedDict, total=False):
    """``GET /api/formats`` 的 ``fields[]``：格式的一个**可设置选项**。

    ``key`` 来自模块 manifest 的 ``user_params``；其余键来自该模块
    ``params_schema.properties.<key>``（见 ``module.ParamProperty``）。
    """

    key: str                       # 选项键（= 模块 params 里的键名）
    type: str                      # string | integer | number | boolean ...
    enum: list[Any]                # 闭合取值集（UI 固定下拉）
    examples: list[Any]            # 建议值（可选可自定义，不是能力上限）
    default: Any                   # 缺省值
    description: str


class FormatView(TypedDict):
    """``GET /api/formats`` 的单条格式（出口契约）。

    ``pipeline`` 不是契约的一部分：它是配置内部结构，UI 需要的是能力视图
    （``fields`` / ``defaults``）；要看配置原文走
    ``get://config/exports$formats``。
    """

    name: str                      # ns:bare
    description: str
    fields: list[FormatField]
    defaults: dict[str, Any]

_STATIC_DIR = Path(__file__).resolve().parent.parent / "static"
_INDEX_CACHE: dict = {"mtime": None, "stamp": None, "text": ""}

# 渲染后的 HTML 里，图片 src 形如：
#   src="/api/internal?uri=assets%3A%2F%2F..."
_INTERNAL_URI_RE = re.compile(r'src="/api/internal\?uri=([^"]+)"')

# 浏览器会话 token 的 cookie 名
_COOKIE_NAME = "lgqm_token"

# browse token 的单次有效期 / 续期绝对上限（秒）：环境缺失时的兜底默认值，
# 与 config.py 的 server.auth.token-ttl / token-max-ttl 默认值一致。
_AUTH_TTL_DEFAULT = 86400
_AUTH_MAX_TTL_DEFAULT = 2592000

# 人工核对码：位数由 server.auth.asking-code.length 决定
# （0 = 不使用核对码，退回 y/N 确认；浏览器显示 → 终端手敲比对）
_AUTH_CODE_DEFAULT_LEN = 6
# 询问分组键的形态（前端生成的随机串）；形态非法 → 当作「独立客户端」
_AUTH_CLIENT_RE = re.compile(r"[0-9a-zA-Z_-]{4,64}")

# 客户端中途断开（刷新 / 关页面 / 取消图片加载）：不是服务端故障，
# 只记 debug，不打 ERROR 堆栈。
_CLIENT_GONE = (BrokenPipeError, ConnectionResetError, ConnectionAbortedError)


def _err_info(resp) -> tuple[str, str]:
    """失败 Response 的 ``(code, message)``（data 非 dict 时安全兜底）。"""
    info = resp.data if isinstance(resp.data, dict) else {}
    return str(info.get("code") or ""), str(info.get("message") or "")


def _is_auth_error(code: str) -> bool:
    """``code`` 是否属于鉴权失败（未携带 / 未识别 / 未授权）。"""
    return code in (ERROR_CODE_UNAUTHORIZED, ERROR_CODE_UNAUTHENTICATED)


def _http_status(code: str, default: int = 404) -> int:
    """语义码 → HTTP 状态码（Issue 4：不再匹配中文文案）。"""
    if _is_auth_error(code):
        return 401
    if code in (ERROR_CODE_MALFORMED, ERROR_CODE_UNSUPPORTED):
        return 400
    if code in (ERROR_CODE_INTERNAL, ERROR_CODE_BUSY):
        return 500
    return default


def _qint(qs: dict, key: str, default: int, *,
          lo: int = 0, hi: int = 10_000) -> int:
    """取整型 query 参数（Issue 10：裸 ``int()`` 遇脏参数会抛穿 handler）。"""
    raw = (qs.get(key) or [""])[0]
    try:
        n = int(str(raw or default))
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, n))


def _is_svg(name: str, ctype: str) -> bool:
    """是否 SVG 内容（Issue 2：SVG 一律转附件下载）。"""
    return str(name or "").lower().endswith(".svg") or str(
        ctype or "").startswith("image/svg+xml")


def _read_cookie(handler, name: str) -> str:
    """从请求头的 Cookie 里取指定 key 的值；没有 → ""。

    交给 ``http.cookies.SimpleCookie``：quoted-string / 转义 / 同名重复都
    由标准库处理（旧实现按 ``;`` 手工切分 + ``startswith`` 前缀匹配）。
    """
    raw = handler.headers.get("Cookie") or ""
    if not raw:
        return ""
    jar = SimpleCookie()
    try:
        jar.load(raw)
    except CookieError:
        return ""
    morsel = jar.get(name)
    return morsel.value if morsel is not None else ""


def _set_cookie_header(value: str, ttl: Optional[float] = None) -> str:
    """构造 ``Set-Cookie`` 头（值经 SimpleCookie 转义：token 含 ``/`` 会加引号）。

    ``ttl`` 秒 → ``Max-Age``；``None`` = 会话级 cookie。
    """
    jar = SimpleCookie()
    jar[_COOKIE_NAME] = value
    morsel = jar[_COOKIE_NAME]
    morsel["path"] = "/"
    morsel["httponly"] = True
    morsel["samesite"] = "Lax"
    if ttl is not None:
        morsel["max-age"] = str(int(ttl))
    return morsel.OutputString()


# ``/api/auth/check`` 的探针 URI：必须落在**任何一次签发都必然包含**的
# 权限上（required 组 manage 的 ``@self``）。旧探针 ``get://config/exports
# $formats`` 依赖 ``config`` 组 —— 那是 default 组、用户可以不勾选，一旦
# 没有该权限，`authed` 恒为 False → 前端把"已授权"误判成"未授权"
# 反复弹授权面板。与 ``/api/auth/info`` 保持同一个探针。
_AUTH_PROBE = "get://security/tokens/query/@self"


# =========================================================================== #
# 授权申请：权限组（config.json 的 server.auth.groups）+ 询问单飞
# =========================================================================== #
#
# 权限组在 config.json 里定义（``server.auth.groups``：组名 → ``{label,
# permission[], type}``）；本模块只负责读取与解析：
#
# - ``required`` 组**始终**随任何一次签发一起授予（前端也会锁住勾选框）；
# - ``default`` 组默认勾选、``optional`` 默认不勾（都是前端交互）；
# - 未知组名直接丢弃（客户端不能自造通配符）。
#
# 鉴权唯一入口仍是 ``UriRegistry.resolve`` 内部的 ``SecurityManager.check``
# —— 本模块不做任何"是否已授权"的判定。


def _auth_config() -> Any:
    """当前进程环境里的 AppConfig（环境缺失 → None）。"""
    from ..core.app_context import AppContext

    env = AppContext.maybe_current()
    return env.config if env is not None else None


def _auth_groups() -> dict:
    """当前权限组表：``server.auth.groups``（环境缺失 → 内置默认）。"""
    cfg = _auth_config()
    groups = getattr(cfg, "server_auth_groups", None)
    if isinstance(groups, dict) and groups:
        return groups
    return DEFAULT_AUTH_GROUPS


def _auth_cookie_days() -> int:
    """授权 cookie 的兜底有效天数（0 = 会话级）。"""
    cfg = _auth_config()
    try:
        return max(0, int(getattr(cfg, "server_auth_cookie_days", 30)))
    except (TypeError, ValueError):
        return 30


def _auth_token_ttl() -> int:
    """browse token 单次有效期（秒；0 = 不过期）。"""
    cfg = _auth_config()
    try:
        return max(0, int(getattr(cfg, "server_auth_token_ttl",
                                  _AUTH_TTL_DEFAULT)))
    except (TypeError, ValueError):
        return _AUTH_TTL_DEFAULT


def _auth_token_max_ttl() -> int:
    """token 续期的绝对上限（秒；0 = 不限制）。"""
    cfg = _auth_config()
    try:
        return max(0, int(getattr(cfg, "server_auth_token_max_ttl",
                                  _AUTH_MAX_TTL_DEFAULT)))
    except (TypeError, ValueError):
        return _AUTH_MAX_TTL_DEFAULT


def _auth_cookie_max_age() -> Optional[float]:
    """cookie 存活秒数（``None`` = 会话级）。

    跟随 token 的**绝对上限**：token 能续到 ``token-max-ttl``，cookie 就得活
    同样久 —— 否则 cookie 先被浏览器丢掉，自动续期链路直接断掉。上限为 0
    （不限制）时退回 ``cookie-days``；两者都为 0 才是会话级。
    """
    max_ttl = _auth_token_max_ttl()
    if max_ttl > 0:
        return float(max_ttl)
    days = _auth_cookie_days()
    return float(days) * 86400.0 if days > 0 else None


def _fmt_ttl(seconds: float) -> str:
    """秒 → 人话（天 / 小时 / 分钟 / 秒），用于控制台提示行。"""
    for unit, size in (("天", 86400), ("小时", 3600), ("分钟", 60)):
        if seconds >= size:
            return f"{seconds / size:g} {unit}"
    return f"{int(seconds)} 秒"


def _auth_code_len() -> int:
    """人工核对码位数（``server.auth.asking-code.length``；0 = 不使用）。

    环境缺失 / 未配置 → 默认 6；AppConfig 已保证非负（负数在构造期报错）。
    """
    cfg = _auth_config()
    try:
        n = max(0, int(getattr(cfg, "server_auth_asking_code_length",
                               _AUTH_CODE_DEFAULT_LEN)))
    except (TypeError, ValueError):
        return _AUTH_CODE_DEFAULT_LEN
    if n > ASKING_CODE_MAX_LEN:
        # 配置层已 fail-fast；这里兜住任何绕过配置校验的路径 —— 位数会被
        # 前端拿去分配内存（离谱值会让页面直接崩），对外只报上限值。
        _log.warning("核对码位数 %d 超出上限 %d，按上限处理",
                     n, ASKING_CODE_MAX_LEN)
        return ASKING_CODE_MAX_LEN
    return n


def _auth_code_shown() -> bool:
    """核对码是否打印到服务端控制台（浏览器窗口**始终**显示核对码）。"""
    cfg = _auth_config()
    return bool(getattr(cfg, "server_auth_asking_code_shown_in_console", True))


def _auth_menu() -> list[dict]:
    """可申请的权限组菜单（前端按 type 渲染勾选框）。"""
    return [
        {"id": gid,
         "label": str(g.get("label") or gid),
         "permission": [str(p) for p in (g.get("permission") or ())],
         "type": str(g.get("type") or "optional")}
        for gid, g in _auth_groups().items()
    ]


def _resolve_permissions(ids) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """勾选的组名 → ``(有效组名, 通配符授权模式)``。

    - ``required`` 组始终授予（勾不勾都一样；前端锁定勾选框）；
    - 未知组名直接丢弃（客户端不能自造通配符）；
    - 顺序按 config 里组的定义顺序，去重。
    """
    wanted = {str(x) for x in (ids or ())}
    picked: list[str] = []
    permissions: list[str] = []
    for gid, g in _auth_groups().items():
        if str(g.get("type") or "optional") != "required" and gid not in wanted:
            continue
        picked.append(gid)
        for p in (g.get("permission") or ()):
            if p not in permissions:
                permissions.append(str(p))
    return tuple(picked), tuple(permissions)


def _permission_lines(picked: tuple[str, ...], ttl: float = 0,
                      max_ttl: float = 0) -> list[str]:
    """控制台询问用的说明行：``▸`` 树状列表（组名 + 组内授权模式）。

    出参是**已排版**的 rich 标记行，由 ``core.console`` 的 ``ask_confirm`` /
    ``ask_code`` 原样打印（不再统一加缩进）；用户可控的组名 / 模式一律
    :func:`..core.console.markup_escape` 转义后再拼进标记里。

    ``ttl`` / ``max_ttl`` 是本次签发的有效期与续期上限（秒；0 = 不限制）：
    用户有权知道授出去的凭证能活多久、会不会自动续。
    """
    groups = _auth_groups()
    if not picked:
        return ["[yellow]未指定权限组，只授予必选组。[/yellow]"]
    marker = tree_marker()          # ▸（码页编不出时自动降级为 ◆ / -）
    lines: list[str] = ["[bold]申请的权限组：[/bold]"]
    for gid in picked:
        g = groups.get(gid) or {}
        label = markup_escape(str(g.get("label") or gid))
        lines.append(f"[cyan]{marker}[/cyan] [bold]{label}[/bold]")
        for p in (g.get("permission") or ()):
            item = markup_escape(str(p))
            lines.append(f"    [cyan]{marker}[/cyan] [dim]{item}[/dim]")
    if ttl > 0:
        tail = (f"有效期 {_fmt_ttl(ttl)}（{int(ttl)} 秒）；页面会自动续期"
                + (f"，最长不超过签发起 {_fmt_ttl(max_ttl)}。"
                   if max_ttl > 0 else "，无绝对上限。"))
    else:
        tail = "未设置过期时间（不会自动续期）。"
    lines.append(f"[dim]{tail}[/dim]")
    return lines


class _AuthGate:
    """授权询问：同 client 只问一次（token 各自签发），异 client 排队各自问。

    修两个问题：

    - 浏览器并发发多个 ``/api/auth/request``（首屏 tree / formats /
      chapter 各一次）会叠出多个询问，控制台排版错乱 —— 同一
      ``client_id`` 的并发申请共享同一次询问；
    - 用户只答了一次，先答中的那个拿到 token，其余请求各自再问一次、
      拿到 n → 全部 403（客户端看到"其余均会报错"）—— 现在等待者复用
      同一次**决定**，**共享的是「用户决定」而不是 token**：每个调用者按
      自己的权限组各自派生 token，不同权限集绝不混发同一枚。

    ``code`` 是**人工核对码**（位数 = ``server.auth.asking-code.length``，
    0 = 不使用）：浏览器窗口显示、终端要求手敲同一个号码（只用于人工比对，
    不是鉴权因子），防止误批准别的窗口 / 客户端的申请。异 ``client_id`` 的
    申请**不复用**别人的决定：等当前询问结束后重新争询问位，用自己的码再问
    一次；同 client 但码不一致同样拒绝（fail-closed）。
    """

    _WAIT_TIMEOUT = 300.0     # 等待同一次询问结果的上限（秒）
    _MAX_ROUNDS = 5           # 异 client 排队重试上限（防活锁）

    def __init__(self) -> None:
        self._cv = threading.Condition()
        self._asking = False
        self._allowed = False
        self._asking_client = ""
        self._asking_code = ""

    def decide(self, permissions, lines, *, code: str, client_id: str,
               ttl: Optional[float] = None,
               renew: Optional[RenewPolicy] = None,
               code_len: int = 0, shown: bool = True) -> str:
        """按本次申请的权限派生 token；被拒绝 / 核对码不符 / 超时 → ``""``。

        ``code_len`` = 核对码位数（0 = 不使用核对码，退回 y/N 确认）；
        ``shown`` = 是否把核对码打印到控制台（浏览器窗口始终显示核对码）。
        """
        for _ in range(self._MAX_ROUNDS):
            mine = False
            allowed = False
            with self._cv:
                if self._asking:
                    if client_id and self._asking_client == client_id:
                        # 同一客户端：共享这一次询问（token 仍各自签发）
                        while self._asking:
                            self._cv.wait(timeout=self._WAIT_TIMEOUT)
                            if self._asking:  # 超时仍未有结果 → 当作拒绝
                                return ""
                        if self._asking_code != code:
                            return ""     # 同 client 但核对码不同 → 不复用
                        allowed = self._allowed
                    else:
                        # 异客户端：等当前询问结束，再自己争询问位（用自己的码）
                        while self._asking:
                            self._cv.wait(timeout=self._WAIT_TIMEOUT)
                            if self._asking:
                                return ""
                        continue
                else:
                    self._asking = True
                    self._asking_client = client_id
                    self._asking_code = code
                    mine = True
            if mine:
                # 注意：询问必须在锁外进行，否则等待者连临界区都进不来
                allowed = self._ask(lines, code, code_len, shown)
            if not allowed:
                return ""
            return self._mint(permissions, ttl=ttl, renew=renew)
        return ""                 # 排队轮次耗尽 → 拒绝（fail-closed）

    def _ask(self, lines, code: str, code_len: int, shown: bool) -> bool:
        allowed = False
        try:
            if code_len > 0:
                allowed = ask_code("允许本地阅读器访问资源？", lines, code,
                                   shown=shown)
            else:
                allowed = ask_confirm("允许本地阅读器访问资源？", lines)
        finally:
            # 询问结果与「本次询问的码」都保留，供等待者比对后再复用
            with self._cv:
                self._allowed = allowed
                self._asking = False
                self._cv.notify_all()
        return allowed

    @staticmethod
    def _mint(permissions, ttl: Optional[float] = None,
              renew: Optional[RenewPolicy] = None) -> str:
        """由启动级 ROOT 派生浏览器会话 token（persistent, prefix=browse）。

        ROOT 取自 ``AppContext.root_token``（**所有 token 都从 ROOT 派生**）；
        环境缺失 / 未携带 ROOT → 拒绝签发（fail-closed）。
        每次申请都新建一枚（persistent 落盘，重启后 cookie 仍有效）；
        ``renew`` 是随 token 下发的续期策略（``None`` = 不可续期）。
        """
        from ..core.app_context import AppContext
        env = AppContext.maybe_current()
        root = env.root_token if env is not None else None
        if root is None:
            _log.warning("AppContext 未携带 ROOT token，拒绝签发浏览器 token")
            return ""
        sec = get_default_security()
        return str(sec.derive(root, permissions, kind=TokenKind.PERSISTENT,
                              prefix="browse", ttl=ttl, note="browse",
                              renew=renew))


_AUTH_GATE = _AuthGate()


_STATIC_REF_RE = re.compile(r"/static/([A-Za-z0-9_.\-]+)")


def _static_stamp() -> int:
    """static/ 三件套的最新 mtime（首页缓存指纹：任一文件变都要重新生成）。"""
    stamp = 0
    for name in ("index.html", "app.js", "style.css"):
        try:
            stamp = max(stamp, (_STATIC_DIR / name).stat().st_mtime_ns)
        except OSError:
            continue
    return stamp


def _versioned_index(text: str) -> str:
    """给 ``/static/xxx`` 引用加 ``?v=<mtime>``：文件一改 URL 就变。

    否则长期开着的标签页 / 浏览器缓存会「旧 app.js 配新 index.html」（或
    反之），表现为面板打开了却内容空白这类极难查的错配。带上版本号后，
    每次刷新都按当前文件取用，天然不会错配。
    """
    def repl(m: "re.Match[str]") -> str:
        rel = m.group(1)
        try:
            v = int((_STATIC_DIR / rel).stat().st_mtime_ns)
        except OSError:
            return m.group(0)
        return f"/static/{rel}?v={v}"

    return _STATIC_REF_RE.sub(repl, text)


def _index_page() -> str:
    """读取静态首页；读不到时返回可读的错误页（Issue 10：不裸抛）。"""
    p = _STATIC_DIR / "index.html"
    try:
        mt = p.stat().st_mtime_ns
    except OSError:
        _log.error("静态首页不可读：%s", p)
        return "<!DOCTYPE html><meta charset=utf-8><title>reader</title>" \
               "<p>静态资源缺失：static/index.html 不可读"
    stamp = _static_stamp()
    try:
        if _INDEX_CACHE["mtime"] != mt or _INDEX_CACHE.get("stamp") != stamp:
            _INDEX_CACHE["text"] = _versioned_index(
                p.read_text(encoding="utf-8"))
            _INDEX_CACHE["mtime"] = mt
            _INDEX_CACHE["stamp"] = stamp
    except (OSError, UnicodeDecodeError) as e:
        _log.error("静态首页读取失败：%s", e)
        return "<!DOCTYPE html><meta charset=utf-8><title>reader</title>" \
               f"<p>静态资源读取失败：{html_lib.escape(str(e))}"
    return _INDEX_CACHE["text"]


def _json_safe(obj: Any) -> Any:
    if obj is None or isinstance(obj, (str, int, float, bool)):
        return obj
    if isinstance(obj, dict):
        return {str(k): _json_safe(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_json_safe(x) for x in obj]
    return str(obj)


def _warm_internal_uris(lib, token: Optional[TokenLike],
                        uris: list[str]) -> None:
    """把内部 URI 展开成 http URL 后提交下载队列（预热）。

    用**本次请求的调用者 token**：``url-bases://assets/`` 的展开也要过
    鉴权（谁调用就用谁的，不再从 lib 上取身份）。
    """
    if lib is None:
        return
    http_urls: list[str] = []
    for u in uris:
        http_urls.extend(lib.asset_store.expand(u, token))
    if http_urls:
        lib.asset_store.submit(http_urls)


def _collect_internal_uris(html: str) -> list[str]:
    """从渲染后的 HTML 里抽出所有 /api/internal?uri=... 的目标 URI。

    - 一层 html.unescape（src 属性被 escape 过）
    - 一层 unquote（``_stream_url`` 里 quote 过）
    """
    out: list[str] = []
    for raw in _INTERNAL_URI_RE.findall(html or ""):
        try:
            out.append(unquote(html_lib.unescape(raw)))
        except Exception:
            continue
    return out


def _module_view(name: str, tok: Optional[TokenLike]) -> Optional[ModuleView]:
    """读一个模块的能力视图（``get://contribution/all/info/module/<ns>/<id>``）。

    失败（无权限 / 未知模块）返回 ``None`` 并记 WARNING：调用方跳过该模块，
    不让整张格式表失败。
    """
    # 身份拆两段 <ns>/<id>（裸名按 builtin，与旧 modules 面的默认口径一致）
    ns, sep, bare = name.partition(":")
    if not sep:
        ns, bare = "builtin", name
    resp = get_default_registry().resolve(
        f"get://contribution/all/info/module/{quote(ns, safe='')}"
        f"/{quote(bare, safe='')}", token=tok)
    if not resp.ok:
        code, msg = _err_info(resp)
        _log.warning("模块能力不可用 name=%r code=%s: %s", name, code, msg)
        return None
    # 登记项视图的三件套在外层，能力信息在 data 里（模块载荷 = ModuleView）
    payload = resp.data.get("data") if isinstance(resp.data, dict) else None
    return cast(ModuleView, payload) if isinstance(payload, dict) else None


def _examples_from(uri: str, tok: Optional[TokenLike]) -> list[str]:
    """按 schema 声明的来源 URI 取建议值（如 ``get://fonts/local`` 的族名）。

    取不到（无权限 / 未知资源）→ ``[]`` 并记 WARNING：建议值缺失不该让整张
    格式表失败（选项本身仍然可用）。
    """
    resp = get_default_registry().resolve(uri, token=tok)
    if not resp.ok:
        code, msg = _err_info(resp)
        _log.warning("建议值来源不可用 uri=%r code=%s: %s", uri, code, msg)
        return []
    out: list[str] = []
    for item in (resp.data if isinstance(resp.data, list) else []):
        name = item.get("family") if isinstance(item, dict) else None
        if isinstance(name, str) and name and name not in out:
            out.append(name)
    return out


def _field_view(key: str, prop: dict, tok: Optional[TokenLike],
                sources: dict[str, list[str]]) -> FormatField:
    """``params_schema.properties.<key>`` → :class:`FormatField`（只带已知键）。

    ``examples_from`` 声明的动态清单按调用者身份解析（``sources`` 按 URI 缓存，
    同一请求内 docx / pdf 只扫一次本机字体）。
    """
    field: FormatField = {"key": key}
    if "type" in prop:
        field["type"] = prop["type"]
    if "enum" in prop:
        field["enum"] = prop["enum"]
    if "examples" in prop:
        field["examples"] = prop["examples"]
    if "examples_from" in prop:
        uri = str(prop["examples_from"])
        if uri not in sources:
            sources[uri] = _examples_from(uri, tok)
        field["examples"] = sources[uri]      # 动态清单盖过 manifest 里的静态声明
    if "default" in prop:
        field["default"] = prop["default"]
    if "description" in prop:
        field["description"] = prop["description"]
    return field


def _formats_view(formats: Any, tok: Optional[TokenLike]) -> list[FormatView]:
    """格式定义 + **能力视图**（``/api/formats`` 的响应体，出口契约）。

    - ``fields``：该格式实际可设置的选项 = pipeline 各步模块 ``user_params``
      的并集（声明顺序、去重），每项带模块声明的 ``type`` / ``enum`` /
      ``examples`` / ``default``；UI 只显示、只提交这些键；
    - ``defaults``：pipeline 各步 ``params`` 的合并值（格式自带默认）。

    先读 pipeline，再依次读各模块的能力（内部 URI）——选项知识只来自模块
    manifest，这里不做任何硬编码：导出引擎 ``_merge_options`` 用同一份
    ``user_params`` 分发，二者天然一致。
    """
    cache: dict[str, Optional[ModuleView]] = {}
    sources: dict[str, list[str]] = {}
    out: list[FormatView] = []
    for fmt in (formats if isinstance(formats, list) else []):
        if not isinstance(fmt, dict):
            continue
        fields: list[FormatField] = []
        seen: set[str] = set()
        defaults: dict[str, Any] = {}
        for step in fmt.get("pipeline") or []:
            name = step.get("module") if isinstance(step, dict) else None
            if not isinstance(name, str) or not name:
                continue
            params = step.get("params")
            if isinstance(params, dict):
                defaults.update(params)
            if name not in cache:
                cache[name] = _module_view(name, tok)
            view = cache[name]
            if view is None:
                continue
            props = (view.get("params_schema") or {}).get("properties")
            for key in view.get("user_params") or []:
                if key in seen:
                    continue
                seen.add(key)
                prop = props.get(key) if isinstance(props, dict) else None
                fields.append(_field_view(str(key),
                                          prop if isinstance(prop, dict) else {},
                                          tok, sources))
        out.append(FormatView(
            name=str(fmt.get("id") or ""),
            description=str(fmt.get("description") or ""),
            fields=fields,
            defaults=defaults,
        ))
    return out


class ExportServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, addr, library: Library, export_dir: Path) -> None:
        self.library = library
        self.export_dir = export_dir
        super().__init__(addr, ExportHandler)

    @property
    def url(self) -> str:
        host, port = self.server_address[:2]
        return f"http://{host}:{port}"


class ExportHandler(BaseHTTPRequestHandler):
    server: ExportServer  # pyright: ignore[reportIncompatibleVariableOverride]

    # 任务 id / 产物文件名 / rel 路径的合法性统一在 ``core.paths``：
    # 只禁**危险**字符（分隔符 / Windows 非法字符 / 控制字符）——中文书名里的
    # ·（）《》 等标点是正常文件名。`\w` 白名单会把它们判成"路径不合法"
    # → 403 / 静默丢弃。`..` 由 _safe_rel 与 VFS._abs 另行拦截。

    # HEAD 复用 GET 的路由，只把响应体丢掉（见 do_HEAD / _put_body）
    _head_only: bool = False

    def log_message(self, format: str, *args: Any) -> None:
        pass

    def _put_body(self, code: int, data: bytes, ctype: str, *,
                  download_name: Optional[str] = None,
                  cache: str = "no-store",
                  sandbox: bool = True) -> None:
        """发响应体 + 安全头（Issue 2）。

        - ``X-Content-Type-Options: nosniff``：禁止浏览器 MIME 嗅探改判类型；
        - ``Content-Security-Policy: sandbox``：内容作为**文档**打开时以沙箱
          渲染，任何脚本都拿不到权限 —— HTML 首页不能加（会把 SPA 自己的
          脚本一并禁掉），由调用方显式关闭；
        - SVG 一律 ``Content-Disposition: attachment``：``<img>`` 内联显示
          不受影响，但直接导航会被下载 —— 同源存储型 XSS 因此消除。
        """
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", cache)
        self.send_header("X-Content-Type-Options", "nosniff")
        if sandbox:
            self.send_header("Content-Security-Policy", "sandbox")
        if download_name:
            self.send_header(
                "Content-Disposition",
                f"attachment; filename*=UTF-8''{quote(download_name)}")
        self.end_headers()
        if self._head_only:              # HEAD：只回头部（Content-Length 照给）
            return
        self.wfile.write(data)

    def _send(self, code: int, body: bytes,
              ctype: str = "application/json; charset=utf-8") -> None:
        # JSON / HTML 文档走这里：加 nosniff，但不沙箱化（SPA 要跑自己的 JS）
        self._put_body(code, body, ctype, sandbox=False)

    def _send_static(self, rel: str) -> None:
        fp = (_STATIC_DIR / rel).resolve()
        if not fp.is_file() or not is_contained(fp, _STATIC_DIR):
            self._json({"error": "not found"}, code=404)
            return
        ctype = {
            ".css": "text/css; charset=utf-8",
            ".js": "application/javascript; charset=utf-8",
            ".svg": "image/svg+xml",
        }.get(fp.suffix, "application/octet-stream")
        try:
            body = fp.read_bytes()
        except OSError as e:                       # Issue 10：不裸抛
            _log.error("静态资源读取失败 %s: %s", fp, e)
            self._err("静态资源不可读", 404)
            return
        self._put_body(200, body, ctype, cache="no-cache",
                       download_name=fp.name if _is_svg(fp.name, ctype)
                       else None)

    def _json(self, obj: Any, code: int = 200) -> None:
        try:
            text = json.dumps(obj, ensure_ascii=False, default=str)
        except Exception:
            text = json.dumps(_json_safe(obj), ensure_ascii=False)
        self._send(code, text.encode("utf-8"))

    def _err(self, msg: str, code: int = 400) -> None:
        self._json({"error": msg}, code)

    # ---- NDJSON 流式通道（先 resolve 鉴权，成功后才写第一字节） ---- #

    def _stream_start(self) -> None:
        """开始流式响应（NDJSON，逐行 flush）。

        全仓未设 ``protocol_version``（默认 HTTP/1.0）：**不写
        Content-Length**，消息体由关闭连接界定（``Connection: close``）。
        若将来有人改成 HTTP/1.1，必须同时改 chunked，否则响应无法结束。
        """
        self.send_response(200)
        self.send_header("Content-Type",
                         "application/x-ndjson; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True

    def _stream_line(self, obj: Any) -> None:
        """写一行 NDJSON 并 flush（断开由调用方按 ``_CLIENT_GONE`` 兜底）。"""
        line = json.dumps(obj, ensure_ascii=False, default=str) + "\n"
        self.wfile.write(line.encode("utf-8"))
        self.wfile.flush()

    def _stream_end(self) -> None:
        """流收尾：置关闭标记（无 Content-Length，由关闭界定消息体）。"""
        self.wfile.flush()
        self.close_connection = True

    def _stream_items(self, stream, *, head: Optional[dict] = None,
                      item_type: Any = None) -> None:
        """把惰性条目流写成 NDJSON：``head``（可选）→ 逐条 → ``{"done": true}``。

        - 鉴权已在 ``resolve`` 内完成，**通过后才走到这里**；
        - typecheck 模式逐条校验 ``item_type``（热路径免检，保护首屏）；
        - 中途异常只能追加 ``{"error": …}`` 行（状态码已发出）；
        - 客户端断开按 ``_CLIENT_GONE`` 吞掉并记 DEBUG，不刷屏。
        """
        try:
            self._stream_start()
            if head is not None:
                self._stream_line(head)
            check = typecheck_enabled()
            for item in stream.items:
                if check and item_type is not None:
                    check_out(item, item_type, where="stream/item")
                self._stream_line(item)
            self._stream_line({"done": True})
            self._stream_end()
        except _CLIENT_GONE as e:
            _log.debug("客户端断开流式响应 path=%s: %s", self.path, e)
        except Exception as e:  # noqa: BLE001（已写字节，只能报错误行）
            _log.exception("流式响应异常 path=%s: %s", self.path, e)
            try:
                self._stream_line({"error": "服务端内部错误"})
            except Exception:  # noqa: BLE001
                pass

    def _reply(self, resp, *, not_found: str = "资源不存在") -> bool:
        """``Response`` → HTTP；已回完错误码时返回 ``False``。

        handler **不做任何授权判定**：只按 ``resp.data["code"]`` 翻译
        状态码（``unauthorized`` → 401，``malformed``/``unsupported``
        → 400，``internal`` → 500，其余 → 404）。
        """
        if resp.ok:
            return True
        code, msg = _err_info(resp)
        # 出参错误契约校验（固定 ErrorInfo，严格；失败只记录、不改响应）
        if isinstance(resp.data, dict):
            check_out(resp.data, ErrorInfo, where="reply/error")
        self._err(msg or not_found, _http_status(code))
        return False

    def _token(self) -> Optional[TokenLike]:
        """本次请求的**调用者身份** = cookie 里的 token（缺失 / 非法 → None）。

        handler **不构造 ctx**：环境由 core 层的 AppContext 提供，这里只
        把「谁在请求」交给 resolve，并负责**文本边界**：cookie 裸串经
        ``TokenStr.of`` 转成 token 类型（这是唯一的 str → token 入口）。
        鉴权仍是 ``UriRegistry.resolve`` 内部的 ``SecurityManager.check``
        —— 唯一鉴权点。
        """
        return TokenStr.of(_read_cookie(self, _COOKIE_NAME))

    def _serve_io(self, f, download_name: Optional[str] = None) -> None:
        """从已打开的 IO **流式**发文件（``f.name`` 是归一后的绝对路径）。

        头部与 :meth:`_put_body` 对齐（nosniff / CSP sandbox / SVG 转附件）；
        分块写出，避免导出产物（可能几百 MB）一次性读入内存。能取到长度就带
        ``Content-Length``，否则由关闭连接界定（HTTP/1.0）。
        """
        name = Path(getattr(f, "name", "") or download_name or "file").name
        ctype = (mimetypes.guess_type(name)[0]
                 or "application/octet-stream")
        try:
            f.seek(0, 2)
            size = f.tell()
            f.seek(0)
        except (AttributeError, OSError, ValueError):
            size = None

        self.send_response(200)
        self.send_header("Content-Type", ctype)
        if size is not None:
            self.send_header("Content-Length", str(size))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "sandbox")
        if download_name or _is_svg(name, ctype):
            self.send_header(
                "Content-Disposition",
                f"attachment; filename*=UTF-8''"
                f"{quote(download_name or name)}")
        self.end_headers()
        if self._head_only:              # HEAD：只回头部
            return
        try:
            while True:
                chunk = f.read(1 << 16)
                if not chunk:
                    break
                self.wfile.write(chunk)
            self.wfile.flush()
        except _CLIENT_GONE:
            _log.debug("客户端断开文件传输 path=%s", self.path)

    def _serve_asset(self, asset,
                     download_name: Optional[str] = None) -> None:
        """``Asset`` → HTTP 响应；不暴露 path，用 ``Asset`` 的读取方法。"""
        data = asset.read_bytes()
        ctype = (mimetypes.guess_type(asset.name)[0]
                 or "application/octet-stream")
        # Issue 2：SVG 一律转附件（<img> 内联不受影响，直接导航变下载）
        name = download_name or (
            asset.name if _is_svg(asset.name, ctype) else None)
        self._put_body(200, data, ctype, download_name=name)

    def _safe_rel(self, rel: str) -> bool:
        return is_valid_rel_path(rel) and ".." not in rel

    def _fail_response(self, msg: str = "服务端内部错误",
                       code: int = 500) -> None:
        """Issue 10 兜底：响应头可能已发出，写失败也只记录不抛出。"""
        try:
            self._err(msg, code)
        except Exception as e:  # noqa: BLE001
            _log.debug("兜底响应发送失败（客户端可能已断开）: %s", e)

    def do_GET(self) -> None:  # noqa: N802
        # Issue 10：异常不再穿出 BaseHTTPRequestHandler（否则空响应 + 断连）
        try:
            self._do_get()
        except _CLIENT_GONE as e:
            _log.debug("客户端断开 path=%s: %s", self.path, e)
        except Exception as e:  # noqa: BLE001
            _log.exception("do_GET 异常 path=%s: %s", self.path, e)
            self._fail_response()

    def do_HEAD(self) -> None:  # noqa: N802
        """HEAD：**静态资源 / 首页**只回头部；其余路径 405（Allow: GET）。

        浏览器不发 HEAD（SPA 走 GET + ``?v=``），受益方是探测型客户端
        （``curl -I`` / 链接检查器 / 部分代理）—— 之前未实现，标准库默认 501。
        """
        path = unquote(urlparse(self.path).path)
        if not (path in ("/", "/index.html") or path.startswith("/static/")):
            self.send_response(405)
            self.send_header("Allow", "GET")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self._head_only = True
        try:
            self.do_GET()                # 复用 GET 的路由与异常兜底
        finally:
            self._head_only = False

    def _do_get(self) -> None:
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        # keep_blank_values：``?paths=`` 表示「根目录」这类显式空值
        # （各端点仍按 ``qs.get(k) or [""]`` 取值，行为与缺省一致）
        qs = parse_qs(parsed.query, keep_blank_values=True)
        lib = self.server.library
        tok = self._token()          # 调用者身份（cookie）；表里没有 → ""

        if path in ("/", "/index.html"):
            self._send(200, _index_page().encode("utf-8"),
                       "text/html; charset=utf-8")
            return
        if path.startswith("/static/"):
            self._send_static(path[len("/static/"):])
            return
        if path == "/api/tree":
            offset = _qint(qs, "offset", 0)    # 断线续传兜底
            limit = _qint(qs, "limit", 0)      # 0 = 全量（流式）
            root_resp = get_default_registry().resolve(
                "get://content/", token=tok)
            if not self._reply(root_resp, not_found="根目录不存在"):
                return
            c = root_resp.data
            meta = c.get("meta") or {}
            resp = get_default_registry().resolve(
                "library://content/?query=children&iter=1"
                f"&offset={offset}&limit={limit}",
                token=tok)
            if not self._reply(resp):
                return
            stream = resp.data
            if not isinstance(stream, ChildrenStream):
                return self._err("目录流不可用", 500)
            # 流式：首行 root + 全量条目数，随后逐条 TreeNode，末行 done
            self._stream_items(stream, head={
                "root": {
                    "kind": "dir",
                    "name": c.get("name", ""),
                    "path": c.get("path", ""),
                    "title": str(meta.get("title") or c.get("title")
                                 or "根目录"),
                    "description": str(meta.get("description") or ""),
                    "source": str(meta.get("source") or ""),
                },
                "total": stream.total,
            }, item_type=TreeNode)
            return
        if path == "/api/node":
            if "path" not in qs:               # 空值 = 根目录；缺参数 = 请求错误
                return self._err("缺少 path", 400)
            p = (qs.get("path") or [""])[0]
            offset = _qint(qs, "offset", 0)
            limit = _qint(qs, "limit", 0)      # 0 = 全量（流式）
            if p and not self._safe_rel(p):
                return self._err("路径不合法", 403)
            resp = get_default_registry().resolve(
                f"library://content/{p}?query=children&iter=1"
                f"&offset={offset}&limit={limit}", token=tok)
            if not self._reply(resp):
                return
            stream = resp.data
            if not isinstance(stream, ChildrenStream):
                return self._err("目录流不可用", 500)
            self._stream_items(stream, head={"total": stream.total},
                               item_type=TreeNode)
            return
        if path == "/api/search":
            q = (qs.get("q") or [""])[0]
            offset = _qint(qs, "offset", 0)
            limit = _qint(qs, "limit", 0)      # 0 = 全量（流式）
            resp = get_default_registry().resolve(
                "library://content/?query=search&iter=1"
                f"&q={quote(q, safe='')}&offset={offset}&limit={limit}",
                token=tok)
            if not self._reply(resp):
                return
            stream = resp.data
            if not isinstance(stream, SearchStream):
                return self._err("搜索流不可用", 500)
            self._stream_items(stream, head={"total": stream.total},
                               item_type=SearchHit)
            return
        if path == "/api/load-status":
            key = (qs.get("key") or [""])[0]
            if not key:
                self._json({"state": "idle"})
                return
            resp = get_default_registry().resolve(
                f"get://task/item/load/{key}", token=tok)
            if not resp.ok:
                code, msg = _err_info(resp)
                if _is_auth_error(code):
                    return self._err(msg, 401)
                self._json({"state": "idle"})
                return
            self._json(resp.data.data)
            return
        if path == "/api/count":
            paths = qs.get("paths") or []
            counts: dict[str, int] = {}
            for p in paths:
                if p and not self._safe_rel(p):
                    continue
                resp = get_default_registry().resolve(
                    f"library://content/{p}?query=count", token=tok)
                if not resp.ok:
                    code, msg = _err_info(resp)
                    if _is_auth_error(code):
                        return self._err(msg, 401)
                    continue
                counts.update((resp.data or {}).get("counts") or {})
            self._json({"counts": counts})
            return

        # ---- 授权探测：前端 ensureAuth() 用它决定是否弹窗 ----
        # 判定交给 resolve（SecurityManager.check 是唯一鉴权点）。
        # 未授权 → resp.data["code"] == "unauthorized" → authed=False；
        # 其余（通过 / 资源不存在）→ authed=True。
        if path == "/api/auth/check":
            resp = get_default_registry().resolve(_AUTH_PROBE, token=tok)
            code, _ = _err_info(resp)
            authed = resp.ok or not _is_auth_error(code)
            self._json({"authed": authed})
            return

        # ---- 当前授权摘要（query @self）：未授权也是 200，供授权面板显示 ----
        if path == "/api/auth/info":
            resp = get_default_registry().resolve(
                "get://security/tokens/query/@self", token=tok)
            if not resp.ok:
                # 无 cookie / 未识别 / 已吊销 / 无 @self 授权 → 未授权（fail-closed）
                self._json({"authorized": False})
                return
            info = resp.data if isinstance(resp.data, dict) else {}
            renew = info.get("renew")
            if not isinstance(renew, dict):
                renew = {}
            self._json({
                "authorized": True,
                "kind": str(info.get("kind") or ""),
                "prefix": str(info.get("prefix") or ""),
                "permissions": [str(p)
                                for p in (info.get("permissions") or ())],
                "issued_at": info.get("issued_at"),
                "expires_at": info.get("expires_at"),
                # 续期状态（前端面板据此显示"可续期 / 单次最多 / 最长至"）
                "renew": {
                    "allowed": bool(renew.get("allowed")),
                    "max_duration": float(renew.get("max_duration") or 0.0),
                    "max_expires_at": float(renew.get("max_expires_at") or 0.0),
                },
            })
            return

        # ---- 权限覆盖判定（@self）：某组权限是否被当前 token 完整覆盖 ----
        # 前端用它给每个权限组打「✓ / ✗ / —」：鉴权仍全在 resolve 内
        # （``covers/@self`` 只判调用者自身）；未携带 token → covered=false。
        if path == "/api/auth/covers":
            perms = [p.strip()
                     for p in (qs.get("permissions") or [""])[0].split(",")
                     if p.strip()]
            if not perms:
                return self._err("缺少 permissions 参数", 400)
            resp = get_default_registry().resolve(
                "get://security/tokens/covers/@self?permissions="
                + quote(",".join(perms), safe=""), token=tok)
            if not resp.ok:
                code, msg = _err_info(resp)
                if code == ERROR_CODE_UNAUTHENTICATED:
                    return self._json({"covered": False})
                return self._err(msg or "覆盖判定不可用", _http_status(code))
            self._json({"covered": bool(resp.data)})
            return

        # ---- 可申请权限组（来自 config，纯元数据，不涉及资源） ----
        # 前端据此渲染勾选框（type: required / default / optional）；
        # 实际签发只认组名，通配符映射留在服务端。
        if path == "/api/auth/permissions":
            self._json({"groups": _auth_menu(),
                        "asking_code": {"length": _auth_code_len()}})
            return

        # ---- 内部资源：<img src> 走这里 ----
        if path == "/api/internal":
            uri = (qs.get("uri") or [""])[0]
            if not uri:
                return self._err("缺少 uri", 400)
            # origin 白名单（防 SSRF）：external 永不可从 HTTP 进来
            parsed = Parser.parse(uri)
            if parsed.origin_type not in ("assets", "content"):
                return self._err("不支持的 origin_type", 403)
            # runner 也要卡：`http(s)://assets/...` 的 origin_type 恰好是
            # assets，但 resolve_as_asset 对 http(s) 会短路到下载队列
            #（asset.py），完全绕过 registry / SecurityManager —— 未鉴权
            # 也能让后端发外部请求并回读结果。http(s) 一律拒。
            if parsed.runner in ("http", "https"):
                return self._err("不支持的 runner", 403)
            # 鉴权 + 分派全在 resolve 里（SecurityManager.check）。
            # 无 cookie / 无效 cookie → data["code"] == unauthorized → 401。
            resp, asset = lib.asset_store.resolve_as_asset(
                uri, tok, allow_download=True)
            if not resp.ok:
                code, msg = _err_info(resp)
                return self._err(msg or "资源不可用",
                                  _http_status(code))
            if asset is None or not asset.exists():
                return self._err("资源不可用", 404)
            return self._serve_asset(asset)

        if path == "/api/chapter":
            if "path" not in qs:               # 空值 = 根目录；缺参数 = 请求错误
                return self._err("缺少 path", 400)
            p = (qs.get("path") or [""])[0]
            # 空 path = 根目录（目录页需要），只拦「有内容但不合法」的路径
            if p and not self._safe_rel(p):
                return self._err("路径不合法", 403)
            # 章节定位就是 ``get://content/<rel>``：交给 resolve，
            # 鉴权 + 分派一起走。无 cookie / 无效 cookie → 401。
            # 占位符加载还在跑 → 先返回 loading，让前端轮询，不阻塞首屏
            st = get_default_registry().resolve(
                f"get://task/item/load/{p}", token=tok)
            if st.ok and str(st.data.data.get("state") or "") == "running":
                self._json({"state": "loading", "path": p})
                return
            try:
                resp = get_default_registry().resolve(
                    f"get://content/{p}", token=tok)
            except Exception as e:
                _log.error("resolve(%s) 失败: %s", p, e, exc_info=True)
                return self._err(
                    f"章节加载失败: {type(e).__name__}: {e}", 500)
            if not resp.ok:
                code, msg = _err_info(resp)
                return self._err(msg or "章节不存在", _http_status(code))
            c = resp.data

            # 出参内容契约校验：章节响应为热路径，仅在 typecheck 模式
            # （trace / debug）开启，避免拖慢首屏。
            if typecheck_enabled() and isinstance(c, dict):
                check_out(c, Chapter, where="reply/chapter")

            # 整批预热：把本章节 HTML 里所有内部 URI 展开成 http URL 后入队。
            # expand / submit 幂等：已缓存 / 已入队 / 已完成自动跳过。
            uris = _collect_internal_uris(c.get("html", ""))
            if uris:
                try:
                    _warm_internal_uris(lib, tok, uris)
                except Exception as e:
                    _log.debug("chapter submit 失败: %s", e)

            nav = lib.nav(p)
            # Chapter 是 TypedDict（运行时无保证）：键可能缺失 / 形态不符，
            # 直接下标会把「缺字段」变成 500，一律按缺省值降级。
            meta = c.get("meta")
            meta = meta if isinstance(meta, dict) else {}
            chain = c.get("chain")
            chain = chain if isinstance(chain, list) else []
            self._json({
                "path": p,
                "title": str(c.get("title", "")),
                "name": str(c.get("name", "")),
                "author": str(meta.get("author", "")),
                "description": str(meta.get("description") or ""),
                "chain": [{"name": x.get("name", ""),
                           "title": x.get("title", "")}
                          for x in chain if isinstance(x, dict)],
                "html": c.get("html", ""),
                "index": nav["index"], "total": nav["total"],
                "prev": nav["prev"], "next": nav["next"],
                "is_dir": bool(c.get("is_dir")),
            })
            return

        if path == "/api/formats":
            resp = get_default_registry().resolve(
                "get://config/exports$formats", token=tok)
            if not self._reply(resp, not_found="导出格式不可用"):
                return
            self._json(_formats_view(resp.data, tok))
            return
        if path == "/api/export/status":
            tid = (qs.get("task") or [""])[0]
            if not tid:
                return self._err("缺少 task", 400)
            resp = get_default_registry().resolve(
                f"get://task/item/export/{tid}", token=tok)
            if not self._reply(resp, not_found="任务不存在"):
                return
            t = resp.data.data
            files = t.get("files") or {}
            self._json({
                "state": t.get("state", ""),
                "done": t.get("done", 0), "total": t.get("total", 1),
                "current": t.get("current", ""),
                "files": list(files),
                "error": t.get("error", ""),
            })
            return

        if path.startswith("/exports/"):
            tail = path[len("/exports/"):]
            tid, _, fname = tail.partition("/")
            # 产物名只允许**单段**：task/files 的键是 basename（safe_name 已把
            # 分隔符换成 `_`），多段路径不可能命中，明确拒绝并区分两类原因。
            if not is_valid_filename(tid):
                return self._err("任务 id 不合法", 403)
            if not fname or not is_valid_filename(fname):
                return self._err("产物名不合法（只能是单段文件名）", 403)
            resp = get_default_registry().resolve(
                f"get://task/item/export/{tid}/{fname}", token=tok)
            if not self._reply(resp, not_found="文件不存在"):
                return
            with resp.data as f:
                self._serve_io(f, download_name=fname)
            return

        self._err("Not Found", 404)

    def do_POST(self) -> None:  # noqa: N802
        try:
            self._do_post()
        except _CLIENT_GONE as e:
            _log.debug("客户端断开 path=%s: %s", self.path, e)
        except Exception as e:  # noqa: BLE001
            _log.exception("do_POST 异常 path=%s: %s", self.path, e)
            self._fail_response()

    def _do_post(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/api/auth/request":
            return self._do_auth_request()
        if parsed.path == "/api/auth/renew":
            return self._do_auth_renew()
        if parsed.path == "/api/auth/revoke":
            return self._do_auth_revoke()
        if parsed.path != "/api/export":
            return self._err("Not Found", 404)

        try:
            length = int(self.headers.get("Content-Length") or 0)
            if length > 4 * 1024 * 1024:
                return self._err("请求过大")
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
        except Exception as e:
            return self._err(f"请求解析失败: {e}")

        # 入参边界校验（已知键宽容，未知键放行；失败只记录、不改流程）
        if not isinstance(payload, dict):
            # check_meta 只记录不抛错；非对象请求体必须在这里挡掉，
            # 否则下面的 payload.get(...) 会 AttributeError → 500。
            return self._err("请求体必须是 JSON 对象", 400)
        check_meta(payload, ExportRequest, where="api/export")
        for t in payload.get("targets") or []:
            if isinstance(t, dict):
                check_meta(t, ExportTarget, where="api/export/target")

        targets = payload.get("targets")
        if not isinstance(targets, list) or not targets:
            return self._err("请先勾选要导出的内容")

        clean: list = []
        for t in targets:
            if not isinstance(t, dict):
                continue
            p = str(t.get("path", "")).strip("/")
            k = "dir" if t.get("kind") == "dir" else "md"
            # 空 path = 根目录：只接受「整目录」（勾选根目录 = 导出整库）
            if p and not self._safe_rel(p):
                continue
            if not p and k != "dir":
                continue
            clean.append({"path": p, "kind": k})
        if not clean:
            return self._err("目标不合法")

        fmt = str(payload.get("format") or "")
        if not fmt:
            return self._err("未指定导出格式")

        options = {
            "font": payload.get("font"),
            "size_pt": payload.get("size_pt"),
            "line_height": payload.get("line_height"),
            "page_size": payload.get("page_size"),
            "margin_top_cm": payload.get("margin_top"),
            "margin_bottom_cm": payload.get("margin_bottom"),
            "margin_left_cm": payload.get("margin_left"),
            "margin_right_cm": payload.get("margin_right"),
            "encoding": payload.get("encoding"),
            "header": payload.get("header"),
            "page_numbers": payload.get("page_numbers"),
            "warm_images": payload.get("warm_images"),
        }

        # 创建导出任务本身就是一次 resolve：origin 创建任务并返回其 URI，
        # 鉴权同样只发生在 resolve 内部（未授权 → 401）。
        # 导出线程更长命：这里传的是**调用者 token**，由 origin 在必要处
        # 派生子 token 给后台任务使用（身份仍是「谁调用就用谁的」的延伸）。
        resp = get_default_registry().resolve(
            f"get://task/new/export/{fmt}", token=self._token(),
            targets=clean, options=options,
            name=str(payload.get("name") or ""))
        if not resp.ok:
            code, msg = _err_info(resp)
            return self._err(msg or "导出失败", _http_status(code, default=400))
        self._json({"task_id": str(resp.data).rsplit("/", 1)[-1]})

    def _read_json_body(self, *, limit: int = 256 * 1024) -> dict:
        """读 JSON 请求体；空 / 非法 → ``{}``（调用方按缺省处理）。"""
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except (TypeError, ValueError):
            return {}
        if length <= 0 or length > limit:
            return {}
        try:
            obj = json.loads(self.rfile.read(length).decode("utf-8"))
        except Exception as e:  # noqa: BLE001
            _log.debug("请求体解析失败: %s", e)
            return {}
        return obj if isinstance(obj, dict) else {}

    def _do_auth_request(self) -> None:
        """浏览器申请授权：前端勾选权限组 → 控制台 y/N → 通过则 Set-Cookie。

        权限组由 ``config.json`` 的 ``server.auth.groups`` 定义，前端只提交
        组名（``{"groups": [...]}``）；未知组名一律丢弃（客户端不能自造
        通配符），``required`` 组始终授予。控制台能看到前端勾了什么组。
        body 缺失（老客户端）→ 按 required + default 组处理。

        人工核对码：前端 ``{"code": "…", "client_id": "…"}`` —— 位数由
        ``server.auth.asking-code.length`` 决定（0 = 不使用核对码，退回
        y/N）：需要时码缺失 / 位数不符 → 400；终端要求手敲浏览器窗口显示的
        号码（``shown-in-console`` 控制是否在控制台打印）。``client_id`` 只作
        询问分组键（同 client 只弹一次、异 client 排队各自问一次），
        **不是授权因子**。

        询问走 ``_AUTH_GATE``：并发请求按客户端的决定复用；
        **每次申请各自派生 token**（不同权限组不混发）。

        cookie 用 HttpOnly + SameSite=Lax：防止 JS 侧 XSS 窃取，
        同时让跨站 POST 拿不到 Set-Cookie 响应（CSRF 保护）。
        有效期由 ``server.auth.token-max-ttl`` 决定（0 = 退回 cookie-days，
        两者皆 0 = 会话级）—— 与 token 的续期上限对齐，cookie 不会先失效。

        token 是**短有效期 + 可续期**：``server.auth.token-ttl`` 决定单次
        时长，签发时折算成 ``RenewPolicy`` 随 token 下发（单次时长 +
        绝对上限），页面自己续期（见 ``/api/auth/renew``）。
        """
        payload = self._read_json_body()
        # 入参边界校验（已知键宽容，未知键放行；失败只记录、不改流程）
        check_meta(payload, AuthRequest, where="api/auth/request")
        # 人工核对码：位数由配置决定；需要核对时缺失 / 位数不符 → 400（fail-closed）
        code_len = _auth_code_len()
        code = str(payload.get("code") or "")
        if code_len > 0:
            if not re.fullmatch(rf"\d{{{code_len}}}", code):
                return self._err(f"缺少有效的 {code_len} 位核对码", 400)
        else:
            code = ""            # 不使用核对码（退回 y/N 确认）
        client = str(payload.get("client_id") or "")
        if not _AUTH_CLIENT_RE.fullmatch(client):
            client = ""           # 形态非法 → 视作独立客户端（码才是比对凭证）
        raw = payload.get("groups")
        if raw is None:                # 老客户端：required + default
            ids: tuple[str, ...] = tuple(
                gid for gid, g in _auth_groups().items()
                if str(g.get("type") or "") in ("required", "default"))
        elif isinstance(raw, list):
            ids = tuple(str(x) for x in raw)
        else:
            return self._err("groups 必须是字符串列表", 400)

        picked, permissions = _resolve_permissions(ids)
        if not permissions:
            return self._err("未勾选任何有效权限组", 400)

        ttl = _auth_token_ttl()
        max_ttl = _auth_token_max_ttl()
        # 单次时长 > 0 才给续期策略：ttl = 0 表示"不过期"，此时续期没有意义
        renew = None
        if ttl > 0:
            renew = RenewPolicy(
                allowed=True, max_duration=float(ttl),
                max_expires_at=(time.time() + max_ttl if max_ttl > 0 else 0.0))
        token = _AUTH_GATE.decide(
            permissions, _permission_lines(picked, ttl, max_ttl),
            code=code, client_id=client, ttl=(float(ttl) or None),
            renew=renew, code_len=code_len, shown=_auth_code_shown())
        if not token:
            return self._err("用户拒绝授权", 403)

        body = json.dumps({"ok": True, "groups": list(picked)},
                          ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Set-Cookie",
                         _set_cookie_header(str(token), _auth_cookie_max_age()))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)


    def _do_auth_renew(self) -> None:
        """续期当前浏览器 token（``renew/@self``）：成功回新的过期时间。

        不可续期（未授予续期策略 / 已过期 / 已达 ``token-max-ttl`` 上限）
        → 401/403。前端静默忽略失败：真过期时数据请求会 401，由既有的
        ``ensureAuth()`` 流程接管重新申请。
        """
        resp = get_default_registry().resolve(
            "get://security/tokens/renew/@self", token=self._token())
        if not resp.ok:
            code, msg = _err_info(resp)
            return self._err(msg or "续期失败",
                             _http_status(code, default=403))
        data = resp.data if isinstance(resp.data, dict) else {}
        body = json.dumps({"ok": True, "expires_at": data.get("expires_at")},
                          ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _do_auth_revoke(self) -> None:
        """撤销当前浏览器 token（``revoke/@self``）：成功后清 cookie。

        目标锁定调用者自身（``@self``），需要 ``get://security/tokens/*/@self``
        授权（内置 ``manage`` 组，required）。撤销成功即 ``Set-Cookie`` 置空
        （``Max-Age=0``）；前端随后强制刷新界面。
        """
        resp = get_default_registry().resolve(
            "get://security/tokens/revoke/@self", token=self._token())
        if not resp.ok:
            code, msg = _err_info(resp)
            return self._err(msg or "撤销失败", _http_status(code))
        body = json.dumps({"ok": True, "revoked": bool(resp.data)},
                          ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        # 置空 + Max-Age=0 = 删除该 cookie
        self.send_header("Set-Cookie", _set_cookie_header("", 0))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)


def _open_url(url: str) -> None:
    try:
        import webbrowser
        webbrowser.open(url)
    except Exception:
        pass


def serve(library: Library, export_dir: str | Path, host: str = "127.0.0.1",
          port: int = 8000, open_browser: bool = False) -> None:
    """阻塞运行 Web 服务器。Ctrl+C 停止。

    运行环境（目录 / 配置 / ROOT token）全部经 ``AppContext`` 读取 ——
    本函数不再自带 project_dir / config_dir 参数。
    """
    export_dir = Path(export_dir)
    export_dir.mkdir(parents=True, exist_ok=True)
    server = ExportServer((host, port), library, export_dir)
    url = server.url
    from ..core.console import console
    console.print(f"\n  [green]本地阅读器已启动[/green]: {url}"
                  f"  [dim]（Ctrl+C 停止）[/dim]\n")
    if open_browser:
        import threading as _th
        _th.Timer(0.8, lambda: _open_url(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        from ..core.console import console as _c
        _c.print("\n[dim]已停止。[/dim]")
    finally:
        server.server_close()