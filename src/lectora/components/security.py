# -*- coding: utf-8 -*-
"""Token 管理：四类凭证 + gitignore 风格通配符匹配（permissions）+ fail-closed。

契约（见 docs/internal_uri.md）：

- TokenKind 四类::

    root        启动时由 ``SecurityManager.take_root()`` **一次性取走**的
                根 token，交给 Session 私有持有到收尾；**其余所有 token
                都由它派生**（ROOT 不可经 URI 或 ``derive`` 再造，manager
                取走后也无法再给出）。
    runtime     进程内临时 token，内部标识 / 访问控制，不落盘。
    persistent  持久化 token，用于外部访问 / 存储；落盘只存 digest+元数据。
    ephemeral   临时操作 token，绝对 TTL，过期自动失效。

- Token 字符串 = ``{kind}:{name}:{data}``::

    kind    有限枚举，作为字符串前缀出现；
    name    限定名：现存 token 内唯一、分层（每段 URI path 安全字符）；
            ROOT 恒为 ``""``，其余非空；
    data    secrets 生成的 URL-safe 随机串（不含 ``:``，解析取最后一个 ``:``）。

  限定名即身份：``derive`` 把相对名拼到父名之后（父名因此**必定**是子名的
  段前缀），调用方给 ``None`` 时由 manager 生成随机段。撤销按名字区落
  （该名及其全部后代），不提供单枚撤销。

- 类型流转（**不得 TokenStr 与裸 str 混用**）::

    传送一律 :data:`TokenLike` / ``TokenLike | None``（``Token`` 与
    ``TokenStr`` 的结构类型）；
    文本 → token 只在边界经 ``TokenStr.of()``（cookie / pipeline JSON /
    URI path）；token → 文本只在出界时 ``str(token)``；
    digest 一律 :class:`TokenDigest`（``TokenDigest.of`` / ``.digest()``）。

- 存储：服务端只存 :class:`TokenDigest`（``blake2b(完整 token 原始字节)``
  的 32 字节 hex）+ 元数据（天然抗拖库，零第三方依赖）。digest 输入是完整
  token 字符串的原始字节，**不是** URI 编码形态（防归一化改变输入）。

- 权限 = **gitignore 风格通配符**（ROOT 不再是特判，只是持有通配符的普通
  token，见 ``ROOT_PERMISSIONS``）；匹配语义就叫**通配符匹配**（glob），
  授权模式不叫 "name" —— ``name`` 一词专指 token 文本里的限定名
  （``{kind}:{name}:{data}``）::

    ``*``    单个路径段内任意字符（不跨 ``/``）
    ``**``   跨 ``/`` 的任意字符
    ``?``    单个非 ``/`` 字符

  **整串 fullmatch，只有一种语义**：没有隐式"目录/前缀"覆盖 ——
  授权模式一律写全，覆盖后代请显式写 ``path/**``（内置权限都是这种式样）。

- **否定权限**：模式以 ``!`` 开头表示**拒绝**（如 ``!get://content/secret/**``）：:

    判定顺序 = 先看否定、再看允许；**否定优先**（命中否定即拒绝，即使同时
    命中允许）。未指定（既不命中允许也不命中否定）**默认拒绝** —— 这就是
    一直以来的 fail-closed，没有开关。

  否定项只收紧权限，因此：派生时**正向**模式必须落在父的正向集合内，而
  否定模式永远允许（``derive`` 会把父的否定**继承**给子 token，子 token
  无法借派生绕过父的限制）。

- **覆盖判定**：:meth:`SecurityManager.covers` 判断"某组模式是否被该 token
  **完整覆盖**"（逐条都要覆盖），供 ``get://security/tokens/covers/@self``
  与网页端的"权限组可用性"标记使用。判定是**保守**的：只在能证明覆盖时给
  ``True``（证明不了 → ``False``）。

- 派生约束：子名 = ``父名 + "/" + 相对名``（相对名缺省时取随机段），因此
  子名必定以父名为段前缀；子 token 的授权模式（permission）必须是父集合的
  子集；子 token 的 TTL 不得晚于父 token；名字与现存 token 撞名（或非 ROOT
  名为空）同样抛 ``ValueError``。

- fail-closed（无开关）：未携带 / 未识别 / 过期 / 模式不匹配 —— 一律拒绝。
"""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import threading
import time
from dataclasses import dataclass, field, replace
from enum import Enum
from pathlib import Path
from typing import (TYPE_CHECKING, Any, Callable, Iterable, NotRequired,
                    Optional, Protocol, TypedDict, TypeVar)

from lectora.components.paths.component import PathsComponent
from lectora.components.resource.types import (ERROR_CODE_UNAUTHENTICATED,
                                              ERROR_CODE_UNAUTHORIZED)
from lectora.core import session
from lectora.core.session import Component
from lectora.typecheck import FreeDict
from lectora.utils.naming import check_qualified_name
from lectora.utils.permissions import glob_regex

if TYPE_CHECKING:  # 仅类型：core.session 运行期不依赖本模块
    from lectora.core.session import Session

# 默认权限：只读 —— 读 assets / content，展开 base 列表，浏览视图与任务。
# 一律**显式通配符**（``xxx/**`` = 其后代；没有隐式目录语义）。
# 不含 open:// / json:// / read:// —— 那些是写路径，由需要写的调用方单独派生。
# 不含 get://security/ —— 派生 / 查询 / 吊销是显式授予的能力。
DEFAULT_PERMISSIONS = (
    "get://assets/**",
    "get://content/**",
    "url-bases://assets/**",
    "library://content/**",
    "get://config/**",
    # 登记项（含模块能力视图 manifest）与本机字体清单：导出面板据此显示选项
    # 与候选值。只读面 all —— 不含 dynamic/new|remove，写动作仍须显式声明。
    "get://contribution/all/**",
    "get://fonts/**",
    # 任务默认可见面：查看 / 管理（取消、删除）与默认开放的创建类型。
    # 更新任务（触网 / 写盘）属可选授权组，不在默认权限里。
    "get://task/list**",
    "get://task/types**",
    "get://task/item/**",
    "get://task/cancel/**",
    "get://task/delete/**",
    "get://task/type/export/schema**",
    "get://task/create/export**",
)

# ROOT token 的授权：gitignore 风格通配符（**无 kind 特判** —— root 只是
# 恰好持有这些权限的普通 token）。``*://**`` 覆盖任意 runner 的任意路径，
# 其余三条是显式能力声明，同时作为通配符语法的活文档：
#
#   *://**                         任意 runner 的任意路径
#   get://content/**               所有 content 子目录
#   get://security/tokens/*/@self  任意 self token 操作（单段操作路径）
#   get://security/**/@self        任意以 @self 结尾的路径
ROOT_PERMISSIONS = (
    "*://**",
    "get://content/**",
    "get://security/tokens/*/@self",
    "get://security/**/@self",
)

_TOKEN_DATA_BYTES = 32          # data 部分的随机字节数（43 字符 URL-safe）
_AUTO_NAME_BYTES = 8            # 自动补的唯一段字节数（11 字符 URL-safe）

def _validate_name(name: str) -> None:
    """token 限定名校验（字符表与 ``Identifier`` 共用）。"""
    check_qualified_name(name, what="token 名称")


class TokenKind(str, Enum):
    """凭证类别（str Enum：可校验、可序列化）。"""
    ROOT = "root"               # 唯一根 token；只经 take_root() 一次性取走
    RUNTIME = "runtime"         # 进程内临时，不落盘
    PERSISTENT = "persistent"   # 落 digest+元数据，用于外部访问/存储
    EPHEMERAL = "ephemeral"     # 绝对 TTL，过期自动失效


class TokenStr(str):
    """字符串化的 Token，格式 ``{kind}:{name}:{data}``。

    - ``kind``：有限枚举，作为字符串前缀出现
    - ``name``：限定名，**可含** ``:`` 与 ``/``；ROOT 为空，其余非空
    - ``data``：secrets 生成，**不含** ``:``（硬约束，决定 ``rpartition`` 可靠）
    """
    __slots__ = ()

    def __new__(cls, value: "Token | str") -> "TokenStr":
        if isinstance(value, Token):
            value = f"{value.kind.value}:{value.name}:{value.data}"
        cls._parse(value)                       # 解析失败即 raise
        return super().__new__(cls, value)

    @classmethod
    def of(cls, value: "TokenLike | str | None") -> "TokenStr | None":
        """**边界归一**：文本 / ``Token`` → ``TokenStr``；空 / 非法形态 → ``None``。

        这是"裸 str → token 类型"的**唯一入口**（cookie / pipeline JSON /
        URI path 等边界处调用）；跨过边界之后全程只有 :data:`TokenLike`，
        不再出现裸 str（fail-closed：非法形态按"未携带"处理）。
        """
        if not value:
            return None
        if isinstance(value, TokenStr):
            return value
        if isinstance(value, Token):
            return cls(value)
        try:
            return cls(str(value))              # 裸文本：构造即校验
        except ValueError:
            return None

    @staticmethod
    def _parse(s: str) -> tuple["TokenKind", str, str]:
        # kind 已知且有限 → 按枚举开头匹配（startswith），
        # 避免 name 里的 ":" 干扰
        for k in TokenKind:
            head = f"{k.value}:"
            if s.startswith(head):
                rest = s[len(head):]            # "component/cli:browse:asdasd"
                # data 不含 ":"，所以最后一个 ":" 就是名字与 data 的分界
                name, sep, data = rest.rpartition(":")
                if not sep or not data:
                    raise ValueError(f"invalid token string: {s!r}")
                if k is TokenKind.ROOT:
                    if name:
                        raise ValueError(
                            f"ROOT token 的名称必须为空：{s!r}")
                else:
                    _validate_name(name)
                return k, name, data
        raise ValueError(f"unknown kind in token: {s!r}")

    @property
    def kind(self) -> "TokenKind":   return self._parse(self)[0]
    @property
    def name(self) -> str:            return self._parse(self)[1]
    @property
    def data(self) -> str:            return self._parse(self)[2]

    def digest(self) -> "TokenDigest":
        return TokenDigest.of(self)

    def __repr__(self) -> str:
        k, name, data = self._parse(self)
        return f"<Token {self.digest()[:16]} {k.value}:{name}:{data[:4]}***{data[-4:]}>"


class TokenDigest(str):
    """Token 的 blake2b-256 hex；唯一比较 / 存储依据。

    摘要原文 = ``f"{kind}:{name}:{data}"`` 的 UTF-8 字节，**含 kind 与 name**。
    """
    __slots__ = ()
    _HEXLEN = 64

    def __new__(cls, hexdigest: str) -> "TokenDigest":
        # 只接受 64 位 hex（这是从存储读回来的路径，不能再 hash）
        if len(hexdigest) != cls._HEXLEN:
            raise ValueError(f"invalid digest length: {len(hexdigest)}")
        try:
            int(hexdigest, 16)
        except ValueError:
            raise ValueError(f"invalid digest: {hexdigest!r}")
        return super().__new__(cls, hexdigest)

    @classmethod
    def of(cls, token: "TokenLike") -> "TokenDigest":
        """``TokenLike`` → digest（唯一入口；**裸 str 不接收**）。

        裸 str 请先经 ``TokenStr.of()`` 过边界；否则非法形态会被原样 hash 成
        一个永不命中的 digest，问题被掩盖。
        """
        if isinstance(token, Token):
            token = TokenStr(token)
        if not isinstance(token, TokenStr):
            raise TypeError(
                f"TokenDigest.of 只接受 TokenLike：{type(token).__name__}")
        raw = str(token).encode("utf-8")        # TokenStr → 普通 str，字节不变
        return cls(hashlib.blake2b(raw, digest_size=32).hexdigest())

    def __repr__(self) -> str:
        return f"<Token {self[:16]} '?:?:####'>"


@dataclass(frozen=True)
class Token:
    """进程内凭证对象；跨边界一律用 ``str(token)``（含 kind 与 name）。

    ``digest()`` 是唯一比较 / 存储依据：``blake2b(f"{kind}:{name}:{data}")``。
    """
    name: str
    data: str
    kind: TokenKind

    def __str__(self) -> TokenStr:
        return TokenStr(self)

    def digest(self) -> TokenDigest:
        return TokenDigest.of(self)

    def __repr__(self) -> str:
        d = self.data
        return (f"<Token {self.digest()[:16]} '{self.kind.value}:{self.name}:{d[:4]}***{d[-4:]}'>")

class TokenLike(Protocol):
    """**传送用的统一 token 形态**（结构类型：`Token` 与 `TokenStr` 都满足）。

    - 所有传 token 的位置（参数 / 字段 / 返回值）一律标 ``TokenLike`` /
      ``TokenLike | None``，**不接受裸 str**；
    - 文本 → token 只在边界经 ``TokenStr.of()``；token → 文本只在出界时
      ``str(token)``；
    - ``None`` 表示"未携带身份"（fail-closed 由此拒绝）。
    """
    def __str__(self) -> str: ...
    def __repr__(self) -> str: ...
    def digest(self) -> TokenDigest: ...
    @property
    def kind(self) -> TokenKind: ...
    @property
    def name(self) -> str: ...
    @property
    def data(self) -> str: ...


# --------------------------------------------------------------------------- #
# 内部：TokenLike → digest（只判型，不做形态转换）
# --------------------------------------------------------------------------- #

def _digest(token: "TokenLike | None") -> Optional[TokenDigest]:
    """``TokenLike`` → digest；``None`` / 误传的非 TokenLike → ``None``。

    只做类型判定，**不做任何形态转换**（文本 → token 一律在边界经
    ``TokenStr.of``）—— 误传的裸 str 在这里按"未携带"处理（fail-closed）。
    """
    if isinstance(token, (Token, TokenStr)):
        return token.digest()
    return None


@dataclass(frozen=True)
class Denial:
    """check 的拒绝结果：``code`` 是 ERROR_CODE_* 语义码。"""
    code: str
    message: str


@dataclass(frozen=True)
class RenewPolicy:
    """token 续期策略（落盘字段 ``renew``）。

    - ``allowed``：是否允许续期。**默认关闭** —— 只有显式授予的 token 能续，
      未授予的一律拒绝（fail-closed）；
    - ``max_duration``：**单次**续期最多"从现在起再活多少秒"（滑动窗口）；
    - ``max_expires_at``：绝对上限时间戳（0 = 无上限），到点后不再续。

    字段名即落盘序列化键名；负数在构造期就拒绝（读盘路径先夹紧再构造）。
    """
    allowed: bool = False
    max_duration: float = 0.0
    max_expires_at: float = 0.0

    def __post_init__(self) -> None:
        if self.max_duration < 0 or self.max_expires_at < 0:
            raise ValueError(
                f"续期策略不接受负值：max_duration={self.max_duration!r} "
                f"max_expires_at={self.max_expires_at!r}")


@dataclass
class TokenInfo:
    """token 的服务端元数据（按 digest 存储；不含 data 明文）。"""
    digest: TokenDigest                       # blake2b(完整 token 原始字节)
    name: str                                 # 限定名（现存 token 内唯一）
    permissions: tuple[str, ...]              # 授权的 URI 模式（gitignore 风格通配符）
    kind: TokenKind = TokenKind.RUNTIME
    note: str = ""
    issued_at: float = 0.0
    expires_at: float = 0.0                   # 0 = 不过期
    parent: Optional[TokenDigest] = None      # 父 token 的 digest（root 无父）
    renew: RenewPolicy = field(default_factory=RenewPolicy)


class PersistedRenew(TypedDict, total=False):
    """持久化记录里的 ``renew`` 子对象。"""
    allowed: bool
    max_duration: float
    max_expires_at: float


class PersistedToken(TypedDict):
    """security 持久化文件中单条 token 记录的已知键契约。"""
    digest: str
    name: str
    permissions: list[str]
    kind: str
    note: NotRequired[str]
    issued_at: NotRequired[float]
    expires_at: NotRequired[float]
    parent: NotRequired[str]
    renew: NotRequired[PersistedRenew]


def _parse_renew(raw: Any) -> RenewPolicy:
    """落盘 / 外部数据 → :class:`RenewPolicy`（宽容：不合规即"不可续期"）。

    旧文件没有 ``renew`` 键 → 默认策略；坏数据（非对象 / 负数 / 类型不符）
    也不能把启动搞崩。
    """
    if not isinstance(raw, dict):
        return RenewPolicy()
    try:
        return RenewPolicy(
            allowed=bool(raw.get("allowed")),
            max_duration=max(0.0, float(raw.get("max_duration") or 0.0)),
            max_expires_at=max(0.0, float(raw.get("max_expires_at") or 0.0)),
        )
    except (TypeError, ValueError):
        return RenewPolicy()

# --------------------------------------------------------------------------- #
# gitignore 风格通配符（权限模式的匹配语义）
# --------------------------------------------------------------------------- #

# 通配符编译的唯一实现在 ``lectora.utils.permissions.glob_regex``：请求串
# **整串 fullmatch** 模式（``*`` 不跨 ``/``、``**`` 跨、``?`` 单字符），
# 没有隐式"目录/前缀"覆盖 —— ``xxx/`` 不覆盖其后代，要覆盖请写 ``xxx/**``。


# --------------------------------------------------------------------------- #
# 模式覆盖 / 相交（按 ``/`` 分段做保守判定）
# --------------------------------------------------------------------------- #
#
# 覆盖 = "任何匹配目标模式的具体 URI 都匹配持有模式"；相交 = "两模式存在
# 共同的具体 URI"。两者都**只在能证明时给 True**（证明不了 → False），
# 因此否定的判定偏向拒绝（fail-closed），绝不会把"其实不可用"标成可用。

def _seg_has_wildcard(seg: str) -> bool:
    return "*" in seg or "?" in seg


def _cover_segs(t_segs: list[str], w_segs: list[str]) -> bool:
    """段序列覆盖：``t_segs`` 覆盖 ``w_segs``。"""
    if not t_segs:
        return not w_segs
    t0, rest_t = t_segs[0], t_segs[1:]
    if t0 == "**":
        if not rest_t and not w_segs:
            # 末尾 ``**`` 编译成 ``.*`` 时仍要求前面那个 ``/``：``a/**``
            # 匹配 ``a/…`` 但不匹配 ``a``。目标已无剩余段 → 不覆盖。
            return False
        return any(_cover_segs(rest_t, w_segs[k:])
                   for k in range(len(w_segs) + 1))     # 吃掉 0..n 段
    if not w_segs:
        return False
    if not _seg_covers(t0, w_segs[0]):
        return False
    return _cover_segs(rest_t, w_segs[1:])


def _seg_covers(t_seg: str, w_seg: str) -> bool:
    """单段覆盖（``w_seg`` 为 ``**`` 时只有 ``**`` 能覆盖）。"""
    if w_seg == "**":
        return t_seg == "**"
    if t_seg == w_seg:
        return True
    if t_seg == "*":                     # 单段任意值 → 覆盖任何单段模式
        return True
    if _seg_has_wildcard(w_seg):         # 目标是模式：证明不了
        return False
    return glob_regex(t_seg).fullmatch(w_seg) is not None


def _seg_may_overlap(a: str, b: str) -> bool:
    """两段是否有交集；两个字面量且不同 → 确定不相交（唯一可判否的情形）。"""
    if a == b or a == "*" or b == "*":
        return True
    if _seg_has_wildcard(a) or _seg_has_wildcard(b):
        return True                      # 通配段可能匹配对方（保守）
    return False


def _overlap_segs(n_segs: list[str], w_segs: list[str]) -> bool:
    """段序列是否相交（保守：可能相交即 True）。"""
    if not n_segs or not w_segs:
        return not n_segs and not w_segs
    n0, rest_n = n_segs[0], n_segs[1:]
    w0, rest_w = w_segs[0], w_segs[1:]
    if n0 == "**" and not rest_n:
        return True                      # 尾部 ``**`` 与任何东西都相交
    if w0 == "**" and not rest_w:
        return True
    if n0 == "**":
        return any(_overlap_segs(rest_n, w_segs[k:])
                   for k in range(len(w_segs) + 1))
    if w0 == "**":
        return any(_overlap_segs(n_segs[k:], rest_w)
                   for k in range(len(n_segs) + 1))
    if not _seg_may_overlap(n0, w0):
        return False
    return _overlap_segs(rest_n, rest_w)


def _pattern_covers(t_pattern: str, w_pattern: str) -> bool:
    """模式覆盖：任何匹配 ``w_pattern`` 的 URI 都匹配 ``t_pattern``。"""
    if not t_pattern or not w_pattern:
        return False
    return _cover_segs(t_pattern.split("/"), w_pattern.split("/"))


def _pattern_overlaps(n_pattern: str, w_pattern: str) -> bool:
    """模式相交（用于否定判定：相交即视为"否定会命中"）。"""
    if not n_pattern or not w_pattern:
        return False
    return _overlap_segs(n_pattern.split("/"), w_pattern.split("/"))


# --------------------------------------------------------------------------- #
# SecurityManager（单例装配见文末「模块级」）
# --------------------------------------------------------------------------- #


class SecurityManager:
    """Token 管理 + 通配符权限匹配（fail-closed）。

    token 表的键是 digest、条目带 TTL 且需要落盘与去重清理，与「按标识查找」
    的注册域不是一类，因此不并入 ``RegistryDomain``。
    """

    def __init__(self, persist_path: Optional[Path] = None) -> None:
        self._tokens: dict[TokenDigest, TokenInfo] = {}   # digest -> TokenInfo
        self._lock: threading.RLock = threading.RLock()   # take_root / _register 会重入
        self._persist_path: Optional[Path] = persist_path
        self._root_taken: bool = False      # ROOT 只允许被取走一次
        self._load_persisted()

    # ---- 发放 / 撤销 ---- #

    def take_root(self) -> Token:
        """**一次性取走** ROOT token（启动序列专用；此后本 manager 无取得途径）。

        - 只允许调用一次；第二次调用抛 ``RuntimeError``（不存在"再次获取"）；
        - 取走后 manager 只剩 digest + 元数据（``TokenInfo``），**无法重建**
          它 —— ROOT 只存在于启动序列手里（入口的局部变量）；
        - ``kind=root`` 不可派生（见 :meth:`derive`）—— 没有任何"再造一枚
          root"的途径。
        """
        with self._lock:
            if self._root_taken:
                raise RuntimeError("ROOT token 只能取一次（启动序列专用）")
            self._root_taken = True
        return self._register(ROOT_PERMISSIONS, kind=TokenKind.ROOT,
                              name="", note="root")

    def derive(self, parent: "TokenLike | None",
               permissions: Iterable[str], *,
               kind: TokenKind = TokenKind.RUNTIME,
               name: Optional[str] = None,
               ttl: Optional[float] = None,
               note: str = "",
               renew: Optional[RenewPolicy] = None) -> Token:
        """由已有 token 派生子 token（唯一发放入口）。

        ``permissions`` 是 gitignore 风格通配符模式列表。``name`` 是**相对父名**
        的一段（可含 ``/`` 多段），子名 = ``父名 + "/" + name`` —— 父名必定是
        子名的段前缀，调用方无法把 token 放进兄弟名字下。``name=None`` 时由
        manager 生成一段随机名。``renew`` 是子 token 的续期策略（``None`` =
        不可续期）。

        约束（对 root 同样成立 —— 它只是持有通配符授权的普通 token）：
        - ``kind=root`` 禁止（ROOT 只经 :meth:`take_root` 一次性取得，
          不存在"再造一枚 root"的途径），否则 ``ValueError``；
        - 授权模式必须是父集合的子集（通配符匹配），否则 ``ValueError``；
        - TTL 不得晚于父 token 的过期时间，否则 ``ValueError``；
        - 续期上限同样不得晚于父 token 的过期时间（``0`` = 无上限视为
          越界），否则 ``ValueError``；
        - 子名在现存 token 内已被占用 → ``ValueError``（过期/吊销后自然释放）。
        """
        if kind is TokenKind.ROOT:
            raise ValueError("ROOT 是启动级凭证（take_root 一次性取得），"
                             "不可派生")
        p_digest = _digest(parent)
        with self._lock:
            p_info = self._tokens.get(p_digest) if p_digest else None
        if p_info is None:
            raise ValueError("父 token 未识别或已吊销")

        norm = self._norm_all(permissions)
        # 正向模式必须被父的**正向模式覆盖**（模式 vs 模式，走保守的
        # _pattern_covers）。不能用 _matches —— 它把子模式当字面串匹配，
        # 父的 `*` 会"命中"子请求的 `**`，权限被放大。
        bad = [p for p in norm
               if not p.startswith("!")
               and not any(_pattern_covers(q, p)
                           for q in p_info.permissions
                           if not q.startswith("!"))]
        if bad:
            raise ValueError(f"派生权限超出父 token 授权范围：{bad[0]!r}")
        # 子 token 的绝对截止不得超过父：ttl=None（"不过期"）时继承父截止
        # （否则子会变成永不过期），显式 ttl 超界仍按契约报错。
        if p_info.expires_at > 0:
            remain = p_info.expires_at - time.time()
            if remain <= 0:
                raise ValueError("父 token 已过期，不可派生")
            if ttl is None:
                ttl = remain
            elif time.time() + ttl > p_info.expires_at:
                raise ValueError("派生 token 的 TTL 不得晚于父 token")
        elif ttl is not None and ttl <= 0:
            raise ValueError(f"ttl 必须为正数：{ttl!r}")

        # 续期上限同样不得超过父：父有期限时，子的绝对上限必须落在父的
        # 期限之内（``0`` = 无上限 = 越界）—— 与 ttl 同一条"派生不得放大"。
        if renew is not None and p_info.expires_at > 0:
            if not renew.max_expires_at or renew.max_expires_at > p_info.expires_at:
                raise ValueError("续期上限不得晚于父 token")

        # 父的否定权限随派生继承：子 token 不能借"重新派生"把父的限制甩掉
        inherit = tuple(p for p in p_info.permissions if p.startswith("!"))
        merged = tuple(dict.fromkeys(norm + tuple(
            p for p in inherit if p not in norm)))

        with self._lock:
            child_name = self._claim_name(p_info.name, name)
            return self._register(merged, kind=kind, name=child_name,
                                  ttl=ttl, note=note, parent=p_digest,
                                  renew=renew)

    def granted_subset(self, parent: "TokenLike | None",
                       permissions: Iterable[str]) -> tuple[str, ...]:
        """返回 ``permissions`` 中**父 token 已授权**的那些（保持传入顺序）。

        未知 / 未携带父 → 空。用于派生前把目标权限收敛到 ``derive`` 不会
        拒绝的范围（越界项由调用方记录告警）。
        """
        if parent is None:
            return ()
        p_digest = parent.digest()
        with self._lock:
            p_info = self._tokens.get(p_digest)
        if p_info is None:
            return ()
        grants = tuple(p_info.permissions)
        out: list[str] = []
        for p in (permissions or []):
            if not p:
                continue
            req = p.strip()
            if req.startswith("!"):
                out.append(p)            # 否定项只收紧权限 → 直接保留
                continue
            if any(_pattern_covers(g, req) for g in grants
                   if not g.startswith("!")):
                out.append(p)
        return tuple(out)

    def infos(self, *, name: str = "",
              kind: Optional["TokenKind"] = None) -> list[TokenInfo]:
        """列出现存 token 的元数据（不返回明文）。

        ``name`` 按**名字区**过滤：该名及其全部后代（``名字/…``）。
        排除 ROOT 与 ``note`` 以 ``internal:`` 开头的进程内部身份
        （``component/<name>``）；过期条目顺带从内存摘掉。
        """
        zone = str(name or "").strip().strip("/")
        with self._lock:
            out: list[TokenInfo] = []
            for digest, info in list(self._tokens.items()):
                if info.kind is TokenKind.ROOT:
                    continue
                if info.note.startswith("internal:"):
                    continue
                if self._expired(info):
                    del self._tokens[digest]
                    continue
                if zone and not (info.name == zone
                                 or info.name.startswith(zone + "/")):
                    continue
                if kind is not None and info.kind is not kind:
                    continue
                out.append(replace(info))
            return sorted(out, key=lambda i: i.issued_at)

    def has_internal(self, name: str) -> bool:
        """名字区内是否含**进程内部身份**（``note`` 以 ``internal:`` 开头）。

        供管理面判断"这个区能不能整体吊销"：内部身份被撤掉会让当前进程失去
        自己的装配身份，必须拦在外面。
        """
        zone = str(name or "").strip().strip("/")
        if not zone:
            return False
        with self._lock:
            return any(
                info.note.startswith("internal:")
                and (info.name == zone or info.name.startswith(zone + "/"))
                for info in self._tokens.values())

    def find_digest(self, digest_prefix: str) -> Optional[TokenDigest]:
        """按 digest 前缀找唯一 token（名字唯一，digest 前缀全局判重）。

        0 条 → ``None``；多条 → ``ValueError``（调用方按用法错误处理）。
        最短 8 位，64 位即全量；不接受非 hex。
        """
        text = str(digest_prefix or "").strip().lower()
        if len(text) < 8:
            raise ValueError("digest 前缀至少 8 位")
        try:
            int(text, 16)
        except ValueError as e:
            raise ValueError(f"digest 前缀不是 hex：{digest_prefix!r}") from e
        hits = [i.digest for i in self.infos()
                if str(i.digest).startswith(text)]
        if not hits:
            return None
        if len(hits) > 1:
            shown = "、".join(str(d)[:12] for d in hits[:5])
            raise ValueError(f"digest 前缀不唯一：{shown}")
        return hits[0]

    def lookup_digest(self, digest: TokenDigest) -> Optional[TokenInfo]:
        """按 digest 查元数据（不接收裸 str；过期 → ``None``）。"""
        with self._lock:
            info = self._tokens.get(digest)
            if info is not None and self._expired(info):
                del self._tokens[digest]
                info = None
            return replace(info) if info is not None else None

    def revoke(self, name: str) -> bool:
        """按**名字区**撤销：该名及其全部后代（``名字/…``）。

        - 撤销粒度只有区，没有"单枚撤销"：叶子 token 撤自己的名字即等于撤它
          这一枚；有后代时连带撤掉，避免"撤销了父却留着可用的子"。
        - 名字为空 / 非 str 不接受（``ValueError`` / ``TypeError``）：空名会
          匹配全部 token（ROOT 名为空），必须显式拒绝。
        - 鉴权由调用方保证（``UriRegistry.resolve`` → ``SecurityManager.check``
          已按 URI 模式放行/拒绝）。

        返回：是否真的移除了 token（区里一枚都没有 → ``False``）。
        """
        if not isinstance(name, str):
            raise TypeError(f"revoke(name) 只接受 str：{type(name).__name__}")
        zone = name.strip().strip("/")
        if not zone:
            raise ValueError("revoke(name) 目标不能为空")
        with self._lock:
            keys = [d for d, info in self._tokens.items()
                    if info.name == zone or info.name.startswith(zone + "/")]
            for d in keys:
                del self._tokens[d]
        if keys:
            self._persist()
        return bool(keys)

    def lookup(self, token: "TokenLike | None") -> Optional[TokenInfo]:
        """按 digest 查元数据；过期返回 ``None``（并顺带清掉）。"""
        if token is None:
            return None
        digest = token.digest()
        with self._lock:
            info = self._tokens.get(digest)
            if info is not None and self._expired(info):
                del self._tokens[digest]
                info = None
            return info

    def lookup_name(self, name: str) -> Optional[TokenInfo]:
        """按限定名查元数据（名字唯一）；未识别 / 过期 → ``None``。"""
        wanted = str(name or "").strip().strip("/")
        if not wanted:
            return None
        with self._lock:
            for digest, info in list(self._tokens.items()):
                if info.name != wanted:
                    continue
                if self._expired(info):
                    del self._tokens[digest]
                    return None
                return info
        return None

    def renew(self, token: "TokenLike | None") -> Optional[TokenInfo]:
        """按续期策略延长 token；不可续 / 已过期 / 到上限 → ``None``。

        新过期时间 = ``min(max(旧 expires_at, now + max_duration),
        max_expires_at)``：单次续期是"从现在起再活 max_duration"的滑动
        窗口，**永远不缩短**原有有效期；``max_expires_at``（0 = 无上限）
        是绝对终点，到点后一律拒绝。成功时落盘一次（persistent），
        返回续期后的元数据快照。

        拒绝矩阵：未携带 / 未识别 / ``kind=root`` / 未授予 ``allowed`` /
        ``max_duration`` 非正 / 已过期 / 已达绝对上限。
        """
        digest = _digest(token)
        if digest is None:
            return None
        return self._renew_digest(digest)

    def renew_name(self, name: str) -> Optional[TokenInfo]:
        """按限定名续期（名字唯一）；未识别 / 不可续 → ``None``。"""
        info = self.lookup_name(name)
        if info is None:
            return None
        return self._renew_digest(info.digest)

    def _renew_digest(self, digest: TokenDigest) -> Optional[TokenInfo]:
        with self._lock:
            info = self._tokens.get(digest)
            if info is None or info.kind is TokenKind.ROOT:
                return None
            policy = info.renew
            if not policy.allowed or policy.max_duration <= 0:
                return None
            now = time.time()
            if self._expired(info):          # 过期不续（与 lookup 同口径：只摘内存）
                del self._tokens[digest]
                return None
            if policy.max_expires_at and now >= policy.max_expires_at:
                return None
            expires = max(info.expires_at, now + policy.max_duration)
            if policy.max_expires_at:
                expires = min(expires, policy.max_expires_at)
            info.expires_at = expires
            snapshot = replace(info)
        self._persist()
        return snapshot

    def is_empty(self) -> bool:
        with self._lock:
            return not self._tokens

    def purge_expired(self) -> int:
        """清掉全部**已过期** token（内存 + 落盘），返回清理条数。

        只由 :meth:`_load_persisted` 在**启动时**调用一次（外加显式调用）：
        过期条目需要清理，但运行期每次查 / 鉴权都顺带落盘太贵 —— 启动那次
        统一收干净，运行期只从内存里摘（见 :meth:`lookup` / :meth:`check`）。
        """
        with self._lock:
            gone = [d for d, info in self._tokens.items() if self._expired(info)]
            for d in gone:
                del self._tokens[d]
        if gone:
            self._persist()
        return len(gone)

    # ---- 检查（fail-closed，无开关） ---- #

    def check(self, token: "TokenLike | None", uri: str) -> Optional[Denial]:
        """``None`` = 放行；``Denial`` = 拒绝。

        拒绝矩阵：未携带 / 未识别 → ``unauthenticated``；
        过期 / 命中否定模式 / 不落在任何通配符模式内 → ``unauthorized``。
        否定（``!pattern``）**优先于允许**；未指定默认拒绝（fail-closed）。
        ROOT 不再是特例 —— 它只是持有 ``ROOT_PERMISSIONS`` 通配符授权的
        普通 token。
        """
        digest = _digest(token)
        if digest is None:
            return Denial(ERROR_CODE_UNAUTHENTICATED, "缺少或未识别的 token")
        with self._lock:
            info = self._tokens.get(digest)
            if info is None:
                return Denial(ERROR_CODE_UNAUTHENTICATED, "缺少或未识别的 token")
            if self._expired(info):
                del self._tokens[digest]
                return Denial(ERROR_CODE_UNAUTHORIZED, "token 已过期")
        return self._check_info(info, uri)

    def check_info(self, info: TokenInfo, uri: str) -> Optional[Denial]:
        """按已取到的元数据判权（``info`` 必须来自 :meth:`lookup` / :meth:`lookup_name`）。

        与 :meth:`check` 同一套匹配语义；``None`` = 放行。
        """
        return self._check_info(info, uri)

    def _check_info(self, info: TokenInfo, uri: str) -> Optional[Denial]:
        if self._expired(info):
            return Denial(ERROR_CODE_UNAUTHORIZED, "token 已过期")
        req = self._norm_request(uri)
        if not req:
            return Denial(ERROR_CODE_UNAUTHORIZED, f"非法 URI：{uri!r}")
        for p in info.permissions:               # 否定优先
            if p.startswith("!") and self._matches(req, p[1:].strip()):
                return Denial(ERROR_CODE_UNAUTHORIZED,
                              f"被否定权限拒绝：{uri}（{p}）")
        for p in info.permissions:
            if not p.startswith("!") and self._matches(req, p):
                return None
        return Denial(ERROR_CODE_UNAUTHORIZED, f"未授权：{uri}")

    def covers(self, token: "TokenLike | None",
               patterns: Iterable[str]) -> bool:
        """该 token 是否**完整覆盖**给定的模式列表（逐条都要覆盖）。

        - 未携带 / 未识别 / 过期 → ``False``（fail-closed）；
        - 正向模式 ``x``：必须被某个正向模式覆盖，且不得与任何否定模式相交；
        - 否定模式 ``!x``：要求 token 也带能覆盖 ``x`` 的否定（否则限制不成立）；
        - 判定**保守**：只在能证明覆盖时给 ``True``（证明不了 → ``False``）。
        """
        info = self.lookup(token)
        if info is None:
            return False
        return self.covers_info(info, patterns)

    def covers_info(self, info: TokenInfo,
                    patterns: Iterable[str]) -> bool:
        """按已取到的元数据判覆盖（语义同 :meth:`covers`）。"""
        if self._expired(info):
            return False
        wanted = [str(p).strip() for p in (patterns or ())
                  if p and str(p).strip()]
        if not wanted:
            return False
        pos = [p for p in info.permissions if not p.startswith("!")]
        neg = [p[1:].strip() for p in info.permissions if p.startswith("!")]
        for want in wanted:
            if want.startswith("!"):
                body = want[1:].strip()
                if not body:
                    continue
                if not any(_pattern_covers(n, body) for n in neg):
                    return False         # token 没有等价或更强的否定
                continue
            if any(_pattern_overlaps(n, want) for n in neg):
                return False             # 否定会命中 → 覆盖不成立
            if not any(_pattern_covers(p, want) for p in pos):
                return False
        return True

    # ---- 内部 ---- #

    def _register(self, permissions: Iterable[str], *, kind: TokenKind,
                  name: str, ttl: Optional[float] = None, note: str = "",
                  parent: Optional[TokenDigest] = None,
                  renew: Optional[RenewPolicy] = None) -> Token:
        if kind is TokenKind.ROOT:
            if name:
                raise ValueError(f"ROOT 的名称必须为空：{name!r}")
        else:
            _validate_name(name)
        expires_at = 0.0
        if ttl is not None:
            if ttl <= 0:
                raise ValueError(f"ttl 必须为正数：{ttl!r}")
            expires_at = time.time() + ttl
        tok = Token(name=name, data=secrets.token_urlsafe(_TOKEN_DATA_BYTES),
                    kind=kind)
        info = TokenInfo(
            digest=tok.digest(), name=name,
            permissions=self._norm_all(permissions), kind=kind, note=note,
            issued_at=time.time(), expires_at=expires_at, parent=parent,
            renew=renew or RenewPolicy(),
        )
        with self._lock:
            if kind is not TokenKind.ROOT and self._name_taken_locked(name):
                raise ValueError(f"token 名称已被占用：{name!r}")
            self._tokens[info.digest] = info
        if kind is TokenKind.PERSISTENT:
            self._persist()
        return tok

    def _claim_name(self, parent_name: str, relative: Optional[str]) -> str:
        """按父名拼出子名（``None`` = 随机段）；占用即 ``ValueError``。

        调用方必须在 ``self._lock`` 内调用：拼名与占名要一次完成，否则两个
        并发派生会拿到同一个名字。
        """
        if relative is None:
            while True:
                seg = secrets.token_urlsafe(_AUTO_NAME_BYTES)
                full = f"{parent_name}/{seg}" if parent_name else seg
                if not self._name_taken_locked(full):
                    return full
        _validate_name(relative)
        full = f"{parent_name}/{relative}" if parent_name else relative
        if self._name_taken_locked(full):
            raise ValueError(f"token 名称已被占用：{full!r}")
        return full

    def _name_taken_locked(self, name: str) -> bool:
        """名字是否被**现存**（未过期）token 占用；顺手释放过期条目。"""
        for digest, info in list(self._tokens.items()):
            if self._expired(info):
                del self._tokens[digest]     # 过期即释放名字，可再次使用
                continue
            if info.name == name:
                return True
        return False

    @staticmethod
    def _expired(info: TokenInfo) -> bool:
        return info.expires_at > 0 and time.time() >= info.expires_at

    def _norm_all(self, permissions: Iterable[str]) -> tuple[str, ...]:
        """权限模式归一：去空白、去空项、``!`` 后不留空格（语法即语义：通配符）。

        ``!`` 前缀是**否定权限**（拒绝），归一成 ``"!" + pattern``；只有一个
        ``!`` 的空项直接丢弃（不构成模式）。
        """
        out: list[str] = []
        for p in (permissions or []):
            if not p or not str(p).strip():
                continue
            s = str(p).strip()
            if s.startswith("!"):
                body = s[1:].strip()
                if not body:
                    continue
                s = "!" + body
            out.append(s)
        return tuple(out)

    @staticmethod
    def _norm_request(uri: str) -> str:
        from urllib.parse import unquote

        from lectora.components.resource.uri import Parser
        try:
            parsed = Parser.parse(uri)
        except Exception:
            return ""
        if not parsed.runner or not parsed.origin_type:
            return ""
        # 鉴权串必须与 origin 实际使用的内容同源：security / external 都会
        # 在鉴权后 unquote 再取 token / name / URL。这里不 unquote，就会
        # 出现"鉴权看 %2F 字面串、执行时变成 /"的错位（单段模式与否定规则
        # 都能被编码绕开）。统一在这个唯一入口解码。
        return f"{parsed.runner}://{parsed.origin_type}{unquote(parsed.path)}"

    @staticmethod
    def _matches(req: str, pattern: str) -> bool:
        """``req`` 是否匹配 ``pattern``（gitignore 风格通配符）；整串 fullmatch。"""
        if not req or not pattern:
            return False
        return glob_regex(pattern).fullmatch(req) is not None

    # ---- persistent 落盘（hash + 元数据；原子写回） ---- #

    def _persist(self) -> None:
        if self._persist_path is None:
            return
        with self._lock:
            # 顺手剔除已过期条目：内存里可能还留着（等启动清理），但绝不能让
            # 它们回到文件里、下次启动又被加载 —— 死 token 不该看起来还有效。
            items = [info for info in self._tokens.values()
                     if info.kind is TokenKind.PERSISTENT
                     and not self._expired(info)]
            payload = [
                {
                    "digest": str(i.digest), "name": i.name,
                    "permissions": list(i.permissions),
                    "kind": i.kind.value, "note": i.note,
                    "issued_at": i.issued_at,
                    "expires_at": i.expires_at,
                    "parent": str(i.parent or ""),
                    "renew": {
                        "allowed": i.renew.allowed,
                        "max_duration": i.renew.max_duration,
                        "max_expires_at": i.renew.max_expires_at,
                    },
                }
                for i in items
            ]
            # 出口契约：磁盘格式即 PersistedToken，与 _load_persisted 的读盘
            # 校验共用同一份声明。
            from lectora.typecheck import check_out
            payload = check_out(payload, list[PersistedToken], where="security-store")
            # 快照与写盘同锁：否则并发 revoke / _register 会用旧快照覆盖
            # 新状态（撤销没落盘 → 重启后 token "复活"）。
            try:
                # 原子写：唯一临时名 + os.replace（mkstemp）。固定 `.tmp`
                # 会在并发下互相覆盖 → 写坏文件，而 _load_persisted 遇
                # JSONDecodeError 会整体放弃。懒 import：core 不反向依赖
                # security，security 才能在模块层自由引用 core。
                from lectora.utils.json import write_json_atomic
                write_json_atomic(self._persist_path, payload)
            except OSError as e:
                # 不阻断签发，但必须可观测（否则"撤销成功"却在盘上）
                import logging
                logging.getLogger(__name__).warning(
                    "security 落盘失败（token 未持久化）：%s", e)

    def _load_persisted(self) -> None:
        if self._persist_path is None or not self._persist_path.is_file():
            return
        try:
            raw = json.loads(self._persist_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        if not isinstance(raw, list):
            return
        from lectora.typecheck import check_meta
        for item in raw:
            if isinstance(item, dict):
                check_meta(item, PersistedToken,
                           where="security-store")
            try:
                name = str(item["name"])
                _validate_name(name)
                parent_raw = str(item.get("parent") or "")
                info = TokenInfo(
                    digest=TokenDigest(str(item["digest"])),
                    name=name,
                    permissions=tuple(item.get("permissions") or ()),
                    kind=TokenKind(str(item.get("kind") or "persistent")),
                    note=str(item.get("note") or ""),
                    issued_at=float(item.get("issued_at") or 0.0),
                    expires_at=float(item.get("expires_at") or 0.0),
                    parent=TokenDigest(parent_raw) if parent_raw else None,
                    renew=_parse_renew(item.get("renew")),
                )
            except (KeyError, ValueError):
                continue
            with self._lock:
                # 名字唯一是签发契约；盘上重复（手改 / 旧数据）只保留先到的一条
                if self._name_taken_locked(name):
                    continue
                self._tokens[info.digest] = info

        # 启动即清掉已过期的记录并回写：否则文件里会一直留着死条目
        # （撤销过 / 过期过的 token 都不该继续出现在盘上，免得看起来"还有效"）。
        self.purge_expired()


# --------------------------------------------------------------------------- #
# Session 组件
# --------------------------------------------------------------------------- #

_ROOT_TOKEN_ATTR = '_SecurityComponent_root_token'

_C = TypeVar("_C", bound=type[Any])


def acquire_token(permissions: Iterable[str]) -> Callable[[_C], _C]:
    """声明组件需要一枚从 ROOT 派生的 ``component/<name>`` 令牌。

    令牌在构造前由 preinit 派生并以 ``token=`` 传入 ``__init__``；``name``
    取组件的声明名（``@marks.component(name)``）。
    用法与普通装饰器一致，必须写在 ``@component`` 之下。
    """
    perms = tuple(permissions)

    def preinit(sess: "Session", kwargs: dict[str, Any],
                ctx: "session.marks.HookContext") -> None:
        sec = sess.get[SecurityComponent]()   # 触发组件装配：ROOT 在此取走
        root = getattr(sess, _ROOT_TOKEN_ATTR)
        if root is None or not isinstance(root, (Token, TokenStr)):
            raise session.SessionError("在 Session 内找不到合法 ROOT Token")
        name = ctx.spec.name or "component"
        kwargs["token"] = sec.derive(
            root, perms, kind=TokenKind.RUNTIME,
            name=f"component/{name}", note=f"internal:component/{name}")

    return session.marks.hook(
        lambda hooks: replace(
            hooks, preinit=tuple(hooks.preinit) + (preinit,)))


@session.marks.component("security")
@session.marks.dependencies(PathsComponent)
class SecurityComponent(Component[SecurityManager]):
    """Session 的 token 管理器（``session.get[SecurityComponent]()``）。

    首次装配时一次性取走 ROOT 并交给 Session 私有持有；本组件不声明
    ``acquire_token`` —— 它是所有派生的根，自己不需要令牌。
    """

    def __init__(self, session: "Session", params: FreeDict,
                 *, token: object = None) -> None:
        self.session: "Session" = session
        self.value: SecurityManager = SecurityManager(
            persist_path=session.get[PathsComponent]().token_store)
        setattr(session, _ROOT_TOKEN_ATTR, self.value.take_root())

    def cleanup(self) -> None:
        delattr(self.session, _ROOT_TOKEN_ATTR)


__all__ = [
    "TokenKind", "Token", "TokenStr", "TokenDigest", "TokenLike",
    "TokenInfo", "RenewPolicy", "Denial",
    "DEFAULT_PERMISSIONS", "ROOT_PERMISSIONS",
    "SecurityManager", "SecurityComponent", "acquire_token",
]
