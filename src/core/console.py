# -*- coding: utf-8 -*-
"""统一控制台：日志 + 进度 + rich Live 状态。

合并原 ``log`` / ``progress`` / ``rich_sink`` 三个模块——它们共享同一个
``err_console``（rich Console），日志要暂停 Live、进度要恢复 Live、
``set_error`` 要写状态，三方互相耦合，拆文件只能跨文件调私有成员。

公开 API 与旧模块一一对应：

    日志：      console / err_console / setup_logging / get_logger /
                out / ok / info / warn / error
    进度：      Progress / ProgressSink / NullSink / TeeSink / as_sink /
                default_sink / stage / Stage / ScopedSink
    Rich：      RichHub / RichSink / get_rich_hub / require_rich_hub /
                rich_available

rich 是**硬依赖**（``requirements.txt``；本模块顶层 import ``rich.console``），
因此不存在"无 rich 的手写降级"分支：取不到 hub 即装配错误，
由 :func:`require_rich_hub` 显式报错（旧 ``ConsoleSink`` 已删除）。

命名沿用旧名以最大程度减少下游改动。
"""
from __future__ import annotations

import atexit
import contextlib
import logging
import os
import sys
import threading
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Callable, Optional, Protocol

from rich.console import Console

if TYPE_CHECKING:
    from rich.progress import TaskID


# =========================================================================== #
# Console 单例（共享）
# =========================================================================== #

# console      → stdout，用户可见消息（ok / info / print）
# err_console  → stderr，警告 / 错误
console: Console = Console(highlight=False, soft_wrap=False)
err_console: Console = Console(stderr=True, highlight=False)

# 日志 + rich 进度条共用**同一个** Console（否则 Live 与日志互相覆盖排版）：
# 默认 stdout —— 这样 ``2> err.log`` 时终端仍能看见全部输出。
_output_console: Console = console

_STDERR_ALIASES = ("stderr", "err", "2")


def set_output_stream(stream: Optional[str] = None) -> Console:
    """设定日志 / 进度条的输出流，返回目标 Console（未知值 → stdout）。"""
    global _output_console
    _output_console = (
        err_console
        if str(stream or "").strip().lower() in _STDERR_ALIASES
        else console
    )
    return _output_console


def get_output_console() -> Console:
    """日志 / 进度条当前的输出目标。"""
    return _output_console


# =========================================================================== #
# 日志（原 core/log.py）
# =========================================================================== #

_LEVELS = {
    "DEBUG": logging.DEBUG,
    "INFO": logging.INFO,
    "WARNING": logging.WARNING,
    "WARN": logging.WARNING,
    "ERROR": logging.ERROR,
    "CRITICAL": logging.CRITICAL,
    "FATAL": logging.CRITICAL,
}

_ROOT_NAME = "reader"
_PREFIX = _ROOT_NAME + "."

_LEVEL_TAG = {
    logging.DEBUG: "DEBUG",
    logging.INFO: "INFO",
    logging.WARNING: "WARNING",
    logging.ERROR: "ERROR",
    logging.CRITICAL: "CRITICAL",
}

_LEVEL_WIDTH = 8      # 容纳 CRITICAL
_LOGGER_WIDTH = 22    # 容纳 [builtins.transform] (21) + 1 空格


def _resolve_level(v) -> int:
    if v is None:
        return logging.INFO
    if isinstance(v, int):
        return v
    return _LEVELS.get(str(v).strip().upper(), logging.INFO)


def _parse_level_spec(spec) -> tuple[int, dict[str, int]]:
    """解析 level spec。返回 ``(root_level, {模块名: level})``。"""
    text = str(spec or "").strip()
    if not text:
        return logging.INFO, {}

    parts = [p.strip() for p in text.split(",") if p.strip()]
    root_level = logging.INFO
    overrides: dict[str, int] = {}
    for p in parts:
        if "=" in p:
            name, _, lvl = p.partition("=")
            name = name.strip()
            if not name:
                continue
            overrides[name] = _resolve_level(lvl.strip())
        else:
            root_level = _resolve_level(p)
    return root_level, overrides


class _Formatter(logging.Formatter):
    """统一格式：``时间 LEVEL [logger] 内容``，列对齐 + 整行着色。"""

    _COLORS = {
        logging.DEBUG: "\033[2m",
        logging.INFO: "\033[36m",
        logging.WARNING: "\033[33m",
        logging.ERROR: "\033[31m",
        logging.CRITICAL: "\033[1;31m",
    }
    _RESET = "\033[0m"

    def __init__(self, *, use_color: bool = False,
                 with_date: bool = False) -> None:
        super().__init__()
        self._use_color = use_color
        self._with_date = with_date

    def format(self, record: logging.LogRecord) -> str:
        name = record.name
        if name.startswith(_PREFIX):
            name = name[len(_PREFIX):]
        if not name:
            name = "-"
        logger_field = f"[{name}]"

        fmt = "%Y-%m-%d %H:%M:%S" if self._with_date else "%H:%M:%S"
        ts = time.strftime(fmt, time.localtime(record.created))
        ms = int(record.msecs)
        time_str = f"{ts}.{ms:03d}"

        level = _LEVEL_TAG.get(record.levelno, record.levelname)

        head = (f"{time_str} "
                f"{level:<{_LEVEL_WIDTH}} "
                f"{logger_field:<{_LOGGER_WIDTH}}")

        msg = record.getMessage()
        if record.exc_info:
            msg = msg + "\n" + self.formatException(record.exc_info)

        line = f"{head} {msg}"

        if not self._use_color:
            return line
        color = self._COLORS.get(record.levelno, "")
        if not color:
            return line
        return f"{color}{line}{self._RESET}"


def _console_supports_color(c: Console) -> bool:
    if os.environ.get("NO_COLOR"):
        return False
    if os.environ.get("TERM", "").lower() == "dumb":
        return False
    return c.color_system is not None


class _RichLoggingHandler(logging.Handler):
    """把 logging 记录交给 rich Console 输出。

    rich 在 Live（进度条）运行期间调用 ``console.print`` 会：
        1) 暂停 Live 刷新；
        2) 清除当前进度条区域；
        3) 打印日志；
        4) 恢复 Live 显示。

    这正是"进度条与日志共存"的正确姿势——绝不能直接写 sys.stderr。
    """

    def __init__(self, target_console: Optional[Console] = None) -> None:
        super().__init__()
        # 未指定时动态取 ``get_output_console()``：运行时切换输出流也生效。
        self._console = target_console

    def emit(self, record: logging.LogRecord) -> None:
        try:
            msg = self.format(record)
            (self._console or get_output_console()).print(
                msg,
                markup=False,       # 消息里可能含 [xxx] 形式，不能当 rich 标记
                highlight=False,
                soft_wrap=True,
                crop=False,
                no_wrap=False,
            )
        except Exception:
            self.handleError(record)


def _reset_reader_levels() -> None:
    for name, obj in list(logging.Logger.manager.loggerDict.items()):
        if not isinstance(obj, logging.Logger):
            continue
        if name == _ROOT_NAME or name.startswith(_PREFIX):
            obj.setLevel(logging.NOTSET)


def _attach_file_handler(root: logging.Logger, log_file: Path | str) -> None:
    p = Path(log_file).expanduser()
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        fh: logging.Handler = logging.FileHandler(p, encoding="utf-8")
    except OSError as e:
        root.warning("无法打开日志文件 %s: %s", p, e)
        return
    fh.setFormatter(_Formatter(use_color=False, with_date=True))
    fh.setLevel(logging.DEBUG)
    setattr(fh, "_lgqm_file", True)
    root.addHandler(fh)


def setup_logging(level="INFO",
                  log_file: Optional[Path | str] = None,
                  stream: Optional[str] = None) -> None:
    """配置 reader logger（幂等）。

    ``stream``：日志 / 进度条的输出流 —— ``stdout``（默认）/ ``stderr``。
    默认 stdout，因此 ``2> err.log`` 时终端仍能看见日志与进度。
    """
    root = logging.getLogger(_ROOT_NAME)
    root_level, overrides = _parse_level_spec(level)

    _reset_reader_levels()
    # 传 None 时不清空已设定的目标（幂等重复调用安全）
    if stream is not None:
        set_output_stream(stream)

    if not root.handlers:
        console_h = _RichLoggingHandler()
        console_h.setFormatter(_Formatter(
            use_color=_console_supports_color(get_output_console()),
            with_date=False,
        ))
        console_h.setLevel(logging.DEBUG)
        root.addHandler(console_h)
        root.propagate = False

    for h in root.handlers:
        h.setLevel(logging.DEBUG)

    if log_file:
        has_file = any(getattr(h, "_lgqm_file", False) for h in root.handlers)
        if not has_file:
            _attach_file_handler(root, log_file)

    root.setLevel(root_level)
    for name, lvl in overrides.items():
        logging.getLogger(_PREFIX + name).setLevel(lvl)


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(_PREFIX + name)


# ---- 语义化便捷输出（用户可见） ---- #

def out(text: str = "", *, style: str = "") -> None:
    console.print(text, style=style or None)


def ok(text: str) -> None:
    console.print(f"[green]{markup_escape(text)}[/green]")


def info(text: str) -> None:
    console.print(f"[cyan]{markup_escape(text)}[/cyan]")


def warn(text: str) -> None:
    err_console.print(f"[yellow]警告: {markup_escape(text)}[/yellow]")


def error(text: str) -> None:
    err_console.print(f"[red]错误: {markup_escape(text)}[/red]")


def markup_escape(text: str) -> str:
    """把**外部字符串**转义成安全的 rich 标记片段（``[`` → ``\\[``）。

    ``ask_confirm`` / ``ask_code`` 按 rich 标记打印 ``lines``；凡是要把
    用户可控文本（权限组名、授权模式、路径…）拼进这些行的地方都要先过这里。
    """
    from rich.markup import escape as _escape
    return _escape(str(text))


def _encodable(target: Console, text: str) -> str:
    """把**目标控制台编码不了**的字符换成 ``?``（保住整行）。"""
    enc = getattr(target, "encoding", None) or "utf-8"
    try:
        text.encode(enc)
        return text
    except LookupError:            # 编码名不认识：原样返回，别把整行涂成 '?'
        return text
    except UnicodeEncodeError:
        return text.encode(enc, errors="replace").decode(enc)


def _safe_print(target: Console, text: str = "") -> None:
    """打印一行（允许 rich 标记）：标记非法 / 码页编不出时逐级降级，**绝不抛异常**。

    询问是安全边界上的交互，排版或码页问题不能把它打断 —— 最坏情况是把编不
    出来的字符换成 ``?``，而不是丢整行、更不是抛错。
    """
    plain = _encodable(target, text)
    for candidate, kwargs in ((text, {}),               # 正常：标记 + 原样
                              (plain, {}),              # 码页降级：仍保留颜色
                              (plain, {"markup": False})):   # 标记非法：纯文本
        try:
            target.print(candidate, **kwargs) # pyright: ignore[reportArgumentType]
            return
        except Exception:
            continue


def tree_marker() -> str:
    """树状列表的层级标记：优先 ``▸``，控制台编不出时退回 ``◆`` / ``-``。

    Windows 中文控制台的 GBK 码页没有 ``▸``(U+25B8)，输出重定向到 ANSI 码页
    时同样编不出来（硬写会抛 ``UnicodeEncodeError``）；``◆``(U+25C6) 在 GBK
    里存在，``▸`` 可用时优先用它（浏览器窗口里始终是 ``▸``）。
    """
    target = get_output_console()
    enc = getattr(target, "encoding", None) or "utf-8"
    for ch in ("▸", "◆", "●", "-"):
        try:
            ch.encode(enc)
        except (UnicodeEncodeError, LookupError):
            continue
        return ch
    return "-"


def _ask_head(target: Console, title: str,
              lines: Optional[list[str]]) -> None:
    """询问版式（两个 ask 共用）：空行 → 黄色标题 → 说明行**原样**输出。

    说明行自带排版与颜色（服务端给的是 ``▸`` 树状列表），因此这里不再统一
    加缩进。
    """
    _safe_print(target)
    _safe_print(target, f"[yellow]{title}[/yellow]")
    for line in (lines or []):
        _safe_print(target, str(line))


#: C 层（GTK/GIO…）直接写进 stderr 的**噪声**特征：命中即整行丢弃。
#: 只放确定没有信息量的（GLib 扫 UWP 应用那几行）；ERROR / CRITICAL 一律保留。
_FOREIGN_NOISE_MARKERS = (
    "GLib-GIO-WARNING",
    "GLib-WARNING",
    "GLib-GObject-WARNING",
)


@contextlib.contextmanager
def capture_foreign_stderr(*, drop=_FOREIGN_NOISE_MARKERS, on_line=None):
    """接管 **C 层**直接写进 fd 2 的输出（Windows 专用；其它平台空操作）。

    GTK/GIO 用 C 层的 ``fprintf(stderr, …)`` 打 ``GLib-GIO-WARNING``，绕开
    Python 与 rich —— Live 不知道有人写了裸字节，进度条 / 日志的排版会被
    撕开。窗口期内把 fd 2 接到管道，由排放线程按行处理：

    - 命中 ``drop`` → 丢弃；
    - 其余 → 交给 ``on_line``（默认原样写回真实 stderr）。

    只在**明确知道会有 C 层输出**的窗口里用（如 PDF 渲染），且越短越好：
    期间 fd 2 上的一切都要过排放线程。日志若也走 stderr（``stream=stderr``）
    就直接放弃接管 —— 那分不开 Python 侧与 C 侧。
    """
    if os.name != "nt" or getattr(get_output_console(), "stderr", False):
        yield []
        return

    seen: list[str] = []

    def _keep(line: str) -> None:
        seen.append(line)
        if on_line is not None:
            on_line(line)

    real = os.dup(2)
    r_fd, w_fd = os.pipe()
    try:
        os.dup2(w_fd, 2)
        # 写端只剩 fd 2：恢复 fd 2 即关闭写端 → 排放线程读到 EOF 退出
        os.close(w_fd)
    except OSError as e:                            # noqa: BLE001
        os.close(r_fd)
        os.close(real)
        _log.debug("接管 stderr 失败（放弃过滤）：%s", e)
        yield seen
        return

    def _drain() -> None:
        buf = b""
        while True:
            try:
                chunk = os.read(r_fd, 4096)
            except OSError:
                break
            if not chunk:
                break
            buf += chunk
            while b"\n" in buf:
                raw, buf = buf.split(b"\n", 1)
                _handle(raw)
        _handle(buf)
        os.close(r_fd)

    def _handle(raw: bytes) -> None:
        line = raw.decode("utf-8", "replace").strip()
        if not line or any(m in line for m in drop):
            return
        _keep(line)
        if on_line is None:
            try:
                os.write(real, (line + "\n").encode("utf-8", "replace"))
            except OSError:                         # noqa: BLE001
                pass

    t = threading.Thread(target=_drain, name="lgqm-stderr-drain", daemon=True)
    t.start()
    try:
        yield seen
    finally:
        try:
            os.dup2(real, 2)        # 关掉管道写端 → 排放线程读到 EOF 退出
        except OSError:             # noqa: BLE001
            pass
        # 先等排放线程写完（它还要用 ``real``），再关 —— 反过来看似更"干净"，
        # 实际会把最后几行写进一个已关闭的 fd（静默丢日志）。
        t.join(2.0)
        os.close(real)


@contextlib.contextmanager
def _progress_paused():
    """询问期间收起 rich 进度条（没 hub / 本来没在跑 → 空操作）。

    ``print`` 钩子只在**打印那一刻**收起 Live；``input()`` 等待期间后台线程
    的重绘照样会盖掉询问行，所以这里整段暂停。
    """
    hub = get_rich_hub()
    if hub is None:
        yield
        return
    with hub.paused():
        yield


def ask_confirm(title: str, lines: Optional[list[str]] = None) -> bool:
    """通用 y/N 询问。非交互 stdin → False（fail-closed）。"""
    if not sys.stdin.isatty():
        _safe_print(err_console,
                    f"[yellow]  ⚠ {title}（stdin 非交互，已拒绝）[/yellow]")
        return False
    # 与日志 / 进度条同流：rich Live 的 print 钩子会先收起进度条再打印，
    # 避免询问与进度条互相覆盖（用别的 Console 会各写各的、排版错乱）。
    target = get_output_console()
    with _progress_paused():
        _ask_head(target, title, lines)
        try:
            answer = input("是否继续？ [y/N] ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            _safe_print(target)
            return False
    return answer in ("y", "yes")


def ask_code(title: str, lines: Optional[list[str]] = None,
             code: str = "", *, shown: bool = True) -> bool:
    """人工核对码确认：要求**手敲浏览器窗口显示的号码**。

    - 非交互 stdin → False（fail-closed，与 :func:`ask_confirm` 一致）；
    - 输入 ``n`` / 回车 / 与 ``code`` 不一致 → False（**错即拒绝**）；
    - ``shown=False`` → **不在控制台打印号码**（只看浏览器窗口），
      由 ``server.auth.asking-code.shown-in-console`` 控制；
    - ``code`` 只用于**人工比对**，不是密钥、不是鉴权因子 —— 目的是防止
      误批准别的窗口 / 客户端的申请。
    """
    if not sys.stdin.isatty():
        _safe_print(err_console,
                    f"[yellow]  ⚠ {title}（stdin 非交互，已拒绝）[/yellow]")
        return False
    # 与日志 / 进度条同流（同 ask_confirm）；等待输入期间 Live 也保持收起
    target = get_output_console()
    with _progress_paused():
        _ask_head(target, title, lines)
        if shown:
            _safe_print(target, "[bold]浏览器窗口显示的核对码："
                               f"[cyan]{code}[/cyan][/bold]")
        else:
            _safe_print(target,
                        "[dim]（核对码未在控制台显示，请看浏览器窗口）[/dim]")
        try:
            answer = input(
                f"请输入浏览器显示的 {len(code)} 位数字（n 取消）：").strip()
        except (EOFError, KeyboardInterrupt):
            _safe_print(target)
            return False
        if answer == code:
            return True
        _safe_print(target, "[yellow]  核对码不一致，已拒绝授权。[/yellow]")
    return False


# =========================================================================== #
# 进度（原 core/progress.py）
# =========================================================================== #

@dataclass
class Progress:
    """一次进度上报。"""

    phase: str = ""           # scan / download / extract / write / render
                              # / warm / done / info
    done: int = 0
    total: int = 0
    bytes_done: int = 0
    bytes_total: int = 0
    current: str = ""
    message: str = ""
    depth: int = 0            # 轨道层级：0 = 主轨（总体，最下）；越大越靠上
    title: str = ""           # 该轨标题（进度条描述）；空则退回 phase

    def percent(self) -> float:
        if self.total > 0:
            return min(1.0, self.done / self.total)
        if self.bytes_total > 0:
            return min(1.0, self.bytes_done / self.bytes_total)
        return 0.0

    def is_final(self) -> bool:
        if self.total > 0 and self.done >= self.total:
            return True
        if self.bytes_total > 0:
            if self.bytes_done >= self.bytes_total:
                return True
            slack = max(1024, self.bytes_total // 200)
            return self.bytes_total - self.bytes_done <= slack
        return False


class ProgressSink(Protocol):
    """进度接收器：同步调用。"""

    def __call__(self, p: Progress) -> None: ...


def as_sink(fn: Callable) -> Callable[[Progress], None]:
    """普通函数原样返回；协程函数惰性挂一个后台事件循环。"""
    import asyncio
    import inspect

    if not inspect.iscoroutinefunction(fn):
        return fn

    holder: dict = {"loop": None}

    def _ensure_loop() -> asyncio.AbstractEventLoop:
        loop = holder["loop"]
        if loop is not None and not loop.is_closed():
            return loop
        loop = asyncio.new_event_loop()
        t = threading.Thread(
            target=loop.run_forever, daemon=True, name="lgqm-progress-loop")
        t.start()
        holder["loop"] = loop
        return loop

    def _sink(p: Progress) -> None:
        try:
            fut = asyncio.run_coroutine_threadsafe(fn(p), _ensure_loop())
            fut.result(timeout=30)
        except Exception:
            pass

    return _sink


class NullSink:
    """什么都不做。"""

    def __call__(self, p: Progress) -> None:
        return


class TeeSink:
    """把同一份 Progress 事件分发给多个 sink；子 sink 异常被吞掉。"""

    def __init__(self, *sinks) -> None:
        self._sinks = [s for s in sinks if s is not None]

    def __call__(self, p: Progress) -> None:
        for s in self._sinks:
            try:
                s(p)
            except Exception:
                pass


def default_sink(name: str = "进度") -> ProgressSink:
    """返回默认 sink（经 RichHub 渲染；rich 是硬依赖）。"""
    return require_rich_hub().make_sink(name)


# =========================================================================== #
# Rich Hub（原 core/rich_sink.py）
# =========================================================================== #

# 内部日志：合并后统一挂 core.console
_log = get_logger("core.console")

_MAX_LOGS = 40


def rich_available() -> bool:
    try:
        import rich  # noqa: F401
        return True
    except ImportError:
        return False


def require_rich_hub() -> RichHub:
    """取全局 RichHub；rich 是硬依赖，取不到即装配错误（fail loud）。"""
    hub = get_rich_hub()
    if hub is None:                         # pragma: no cover - rich 是硬依赖
        raise RuntimeError(
            "rich 未安装：reader 的日志/进度依赖 rich（见 requirements.txt）")
    return hub


def _fmt_bytes(n: float) -> str:
    if n < 1024:
        return f"{int(n)} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} kB"
    if n < 1024 * 1024 * 1024:
        return f"{n / 1048576:.1f} MB"
    return f"{n / 1073741824:.2f} GB"


def _fmt_eta(seconds: Optional[float]) -> str:
    """剩余时间文本；未知（None / 无样本）返回空串，不画 ``--:--:--`` 占位。"""
    if seconds is None:
        return ""
    seconds = max(0, int(seconds))
    minutes, sec = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:d}:{minutes:02d}:{sec:02d}"


def _build_progress(target: Console):
    from rich.progress import BarColumn
    from rich.progress import Progress as RichProgress
    from rich.progress import ProgressColumn, TaskProgressColumn, TextColumn
    from rich.text import Text

    class _AdaptiveSizeColumn(ProgressColumn):
        def render(self, task):
            mode = task.fields.get("mode", "count")
            done = int(task.completed or 0)
            total = task.total
            if mode == "bytes":
                if total:
                    return Text(f"{_fmt_bytes(done)} / {_fmt_bytes(int(total))}")
                return Text(_fmt_bytes(done))
            if total:
                return Text(f"{done} / {int(total)}")
            return Text(str(done))

    class _AdaptiveSpeedColumn(ProgressColumn):
        def render(self, task):
            speed = task.speed
            if speed is None:
                return Text("")
            mode = task.fields.get("mode", "count")
            if mode == "bytes":
                return Text(f"{speed / 1048576:.2f} MB/s")
            return Text(f"{speed:.1f} 项/s")

    class _AdaptiveTimeColumn(ProgressColumn):
        """剩余时间：算不出就不显示（总进度 / 分包计数前期都没有样本）。"""

        def render(self, task):
            if task.total is None:
                return Text("")
            return Text(_fmt_eta(task.time_remaining))

    return RichProgress(
        TextColumn("[bold blue]{task.description}"),
        BarColumn(bar_width=None),
        TaskProgressColumn(),
        _AdaptiveSizeColumn(),
        _AdaptiveSpeedColumn(),
        _AdaptiveTimeColumn(),
        console=target,            # 与日志同流，避免 Live 与日志互相覆盖
        transient=False,
        refresh_per_second=30,
        speed_estimate_period=20.0,
    )


class _InfoEvent:
    """给 _record_progress_locked 用的伪 Progress。"""
    __slots__ = ("phase", "message", "done", "total", "bytes_done",
                 "bytes_total", "current", "depth", "title")

    def __init__(self, message: str) -> None:
        self.phase = "info"
        self.message = message
        self.done = 0
        self.total = 0
        self.bytes_done = 0
        self.bytes_total = 0
        self.current = ""
        self.depth = 0
        self.title = ""


class RichHub:
    """全进程进度条中枢：一个 rich.Progress，多 source × 多轨（depth）task。"""

    def __init__(self) -> None:
        try:
            from rich.text import Text
        except ImportError as e:
            raise RuntimeError("rich 未安装；请 pip install rich") from e

        self._Text = Text
        self._progress = _build_progress(get_output_console())
        self._tasks: dict[tuple, "TaskID"] = {}
        self._task_mode: dict[tuple, str] = {}
        self._task_phase: dict[tuple, str] = {}
        self._task_desc: dict[tuple, str] = {}
        self._states: dict[str, dict] = {}

        self._lock = threading.Lock()
        self._started = False
        self._started_lock = threading.Lock()

    # ---- 生命周期 ---- #

    def _ensure_started(self) -> None:
        if self._started:
            return
        with self._started_lock:
            if not self._started:
                self._progress.start()
                self._started = True
                _log.debug("rich hub started")

    def stop(self) -> None:
        if self._started:
            try:
                self._progress.stop()
            except Exception:
                pass
            self._started = False

    @contextlib.contextmanager
    def paused(self):
        """收起进度条一段时间（**询问 / 独占终端的输入**用）。

        导出在后台线程跑着时，Live 每秒重绘几次会把刚打印的询问行盖掉 ——
        表现为「询问窗口被静默隐藏」，用户以为卡住了。询问期间先把 Live
        收起来，退出时按原样拉回去（本来就没在跑 → 收放都是空操作）。
        """
        with self._started_lock:
            was_started = self._started
            if was_started:
                try:
                    self._progress.stop()
                except Exception:                  # noqa: BLE001 —— 收起失败也要继续
                    pass
                self._started = False
        try:
            yield
        finally:
            if was_started:
                with self._started_lock:
                    if not self._started:
                        try:
                            self._progress.start()
                            self._started = True
                        except Exception:          # noqa: BLE001
                            _log.debug("进度条恢复失败（不阻塞询问结果）",
                                       exc_info=True)

    def _maybe_stop_if_idle(self) -> None:
        with self._lock:
            idle = not self._tasks
        if not idle:
            return
        with self._started_lock:
            if self._started:
                try:
                    self._progress.stop()
                except Exception:
                    pass
                self._started = False

    # ---- sink 工厂 ---- #

    def make_sink(self, name: str) -> "RichSink":
        return RichSink(self, name)

    # ---- 状态快照 ---- #

    def _ensure_state_locked(self, name: str) -> dict:
        st = self._states.get(name)
        if st is None:
            st = {
                "state": "running",
                "phase": "",
                "done": 0,
                "total": 0,
                "message": "",
                "logs": [],
                "error": "",
                "started_at": time.monotonic(),
                "finished_at": 0.0,
            }
            self._states[name] = st
        return st

    def start_task(self, name: str) -> None:
        """为某个 name 显式开一个状态位。"""
        with self._lock:
            self._states[name] = {
                "state": "running",
                "phase": "",
                "done": 0,
                "total": 0,
                "message": "",
                "logs": [],
                "error": "",
                "started_at": time.monotonic(),
                "finished_at": 0.0,
            }

    def _record_progress_locked(self, name: str, p) -> None:
        st = self._ensure_state_locked(name)
        phase = p.phase or ""
        if phase == "info":
            if p.message:
                st["message"] = p.message
                stamp = time.strftime("%H:%M:%S")
                st["logs"].append(f"{stamp} {p.message}")
                if len(st["logs"]) > _MAX_LOGS:
                    del st["logs"][:len(st["logs"]) - _MAX_LOGS]
            return
        if phase == "done":
            st["state"] = "done"
            st["finished_at"] = time.monotonic()
            return
        if phase:
            st["phase"] = phase
            total = p.total or p.bytes_total
            done = p.done or p.bytes_done
            if total > 0:
                st["total"] = int(total)
            if done > 0 or total > 0:
                st["done"] = int(done)
            if p.current:
                st["message"] = p.current
            if p.message:
                st["message"] = p.message

    def set_error(self, name: str, error: str) -> None:
        _log.debug("set_error name=%s error=%s", name, error)
        with self._lock:
            st = self._ensure_state_locked(name)
            st["state"] = "error"
            st["error"] = error
            st["message"] = f"失败：{error}"
            st["finished_at"] = time.monotonic()

    def get_state(self, name: str) -> Optional[dict]:
        with self._lock:
            st = self._states.get(name)
            if st is None:
                return None
            snap = dict(st)
            snap["logs"] = list(st.get("logs") or [])
            snap["elapsed"] = (snap.get("finished_at") or time.monotonic()) \
                - snap.get("started_at", time.monotonic())
            return snap

    # ---- 日志 ---- #

    def log(self, name: str, message: str) -> None:
        self._ensure_started()
        line = self._Text.assemble((f"[{name}] ", "cyan"), message)
        self._progress.console.print(line, highlight=False)
        with self._lock:
            self._record_progress_locked(name, _InfoEvent(message))

    # ---- 进度 ---- #

    def report(self, name: str, p) -> None:
        self._ensure_started()
        phase = p.phase or ""
        if not phase:
            return
        depth = int(getattr(p, "depth", 0) or 0)

        # 状态快照（WebView）只认主轨：「总体」语义不随细节轨道漂移。
        if depth == 0:
            with self._lock:
                self._record_progress_locked(name, p)

        # 与 Progress.percent / is_final 同一优先级：**有 count 计数就用
        # count**，只给了 bytes 才用 bytes。「既报分包数又顺带报已下字节」
        # 的调用方（TXT 分包下载：端点无 Content-Length）若被判成 bytes
        # 模式，bytes_total 缺失 → 进度条 indeterminate、永不标记完成。
        if p.total > 0 or p.done > 0:
            mode = "count"
            total: Optional[int] = p.total if p.total > 0 else None
            completed: Optional[int] = p.done
        elif p.bytes_total > 0 or p.bytes_done > 0:
            mode = "bytes"
            total = p.bytes_total if p.bytes_total > 0 else None
            completed = p.bytes_done
        else:
            mode = "count"
            total = None
            completed = None

        lane = (name, depth)
        desc = f"{name} · {getattr(p, 'title', '') or phase}"

        with self._lock:
            tid = self._tasks.get(lane)
            prev_phase = self._task_phase.get(lane)
            cur_mode = self._task_mode.get(lane)
            # 同轨换 phase / 模式：rich 的 mode 建时锁死，旧 task 必须重建
            if tid is not None and (
                    (prev_phase and prev_phase != phase)
                    or (cur_mode is not None and cur_mode != mode)):
                try:
                    self._progress.remove_task(tid)
                except Exception:
                    pass
                tid = None
                self._tasks.pop(lane, None)
                self._task_mode.pop(lane, None)

            if tid is None:
                tid = self._progress.add_task(desc, total=total, mode=mode)
                self._tasks[lane] = tid
                self._task_mode[lane] = mode
                self._task_phase[lane] = phase
                self._task_desc[lane] = desc
                if depth > 0:          # 新开一层：按层级重排（深层在上）
                    self._reorder_lanes_locked(name)
                    tid = self._tasks[lane]
            else:
                self._task_phase[lane] = phase
                if self._task_desc.get(lane) != desc:
                    self._task_desc[lane] = desc
                    try:
                        self._progress.update(tid, description=desc)
                    except Exception:
                        pass

        if completed is None:
            return
        with self._lock:                  # 期间可能有别的线程新开了一层（重排）
            tid = self._tasks.get(lane, tid)
        self._progress.update(tid, completed=completed, total=total)

    def _task_by_id(self, tid: "TaskID"):
        """按 TaskID 取 rich Task（``tasks`` 是列表，不能用 id 当下标）。"""
        try:
            ids = self._progress.task_ids
            return self._progress.tasks[ids.index(tid)]
        except (ValueError, IndexError):
            return None

    def _reorder_lanes_locked(self, name: str) -> None:
        """按 depth 降序重建该来源的 task 列表（深层在上、主轨在下）。

        rich 只能追加，没有插入 / 移动 API；因此只在**新开一层**时重建一次。
        重建会重置该 task 的速度估计，代价可接受。
        """
        lanes = sorted((d for (n, d) in self._tasks if n == name), reverse=True)
        if len(lanes) <= 1:
            return
        for d in lanes:
            lane = (name, d)
            tid = self._tasks.get(lane)
            if tid is None:
                continue
            task = self._task_by_id(tid)
            if task is None:
                continue
            desc = self._task_desc.get(lane) or str(task.description)
            fields = dict(task.fields)
            total = int(task.total) if task.total is not None else None
            completed = int(task.completed or 0)
            try:
                self._progress.remove_task(tid)
            except Exception:
                continue
            try:
                self._tasks[lane] = self._progress.add_task(
                    desc, total=total, completed=completed, **fields)
            except Exception:
                continue

    def finish_lane(self, name: str, depth: int) -> None:
        """只收掉某一条子轨（depth>0），主轨与其它层不受影响。"""
        lane = (name, depth)
        with self._lock:
            tid = self._tasks.pop(lane, None)
            self._task_mode.pop(lane, None)
            self._task_phase.pop(lane, None)
            self._task_desc.pop(lane, None)
        if tid is not None:
            try:
                self._progress.remove_task(tid)
            except Exception:
                pass
        self._maybe_stop_if_idle()

    def finish(self, name: str) -> None:
        """移除该 source 的全部 task；若已无任何 task，停止 Live 以清除屏幕。"""
        _log.debug("finish name=%s", name)
        with self._lock:
            keys = [k for k in self._tasks if k[0] == name]
            tids = [self._tasks.pop(k) for k in keys]
            for k in keys:
                self._task_mode.pop(k, None)
                self._task_phase.pop(k, None)
                self._task_desc.pop(k, None)
            st = self._states.get(name)
            if st is not None and st.get("state") == "running":
                st["state"] = "done"
                st["finished_at"] = time.monotonic()
        for tid in tids:
            try:
                self._progress.remove_task(tid)
            except Exception:
                pass
        self._maybe_stop_if_idle()


class RichSink:
    """单个 source 的进度 sink。"""

    def __init__(self, hub: RichHub, name: str) -> None:
        self._hub = hub
        self._name = name

    def __call__(self, p) -> None:
        if p.phase == "info":
            if p.message:
                self._hub.log(self._name, p.message)
            else:
                self._hub.report(self._name, p)
            return
        if p.phase == "done":
            if p.message:
                self._hub.log(self._name, p.message)
            depth = int(getattr(p, "depth", 0) or 0)
            if depth > 0:                 # 只收本层子轨，主轨继续
                self._hub.finish_lane(self._name, depth)
            else:
                self._hub.finish(self._name)
            return
        self._hub.report(self._name, p)


# =========================================================================== #
# 阶段进度（contextmanager）
# =========================================================================== #
#
# 调用点不再手工拼 ``Progress(...)``、也不再各自写 ``last_tick`` 节流：
#
#     with stage(ctx.progress, "写入章节", total=len(chapters)) as st:
#         for i, ch in enumerate(chapters, 1):
#             ...
#             st.update(done=i, current=ch.rel)
#
# 需要「总体 + 单个」两层时开子阶段（深层显示在上、主轨在下）：
#
#     with stage(ctx.progress, "分包下载", total=parts) as bar:
#         for i, part in enumerate(parts, 1):
#             with bar.child(f"分包 {i}/{parts}") as item:
#                 got = download(..., on_bytes=item.on_bytes)
#             bar.advance()

_DEFAULT_STAGE_TICK = 0.05


class ScopedSink:
    """把下层上报的进度整体抬到某一层（给手工拼 ``Progress`` 的旧代码用）。

    ``Stage`` 自己按绝对层级上报；本包装器只解决「模块不知道自己在第几层」：
    pipeline 把步骤里的模块进度放进「当前步骤」这条子轨。
    """

    def __init__(self, sink: ProgressSink, base: int = 0) -> None:
        self.target: ProgressSink = getattr(sink, "target", sink)
        self.depth = int(base)

    def __call__(self, p: Progress) -> None:
        if isinstance(p, Progress):
            self.target(replace(p, depth=self.depth + int(p.depth or 0)))
        else:                       # _InfoEvent 等伪进度：层级无意义
            self.target(p)


class Stage:
    """一级进度轨：进入发首帧、退出收条，内部自带节流。

    同一层内一次只保留一条进度（``phase`` 变化即换条）；``child()`` /
    ``sub_sink()`` 往下开一层，深层显示在上、主轨（depth=0）在下。
    """

    def __init__(self, sink: ProgressSink, title: str = "", total: int = 0, *,
                 phase: str = "progress", depth: Optional[int] = None,
                 bytes_total: int = 0, current: str = "",
                 tick: float = _DEFAULT_STAGE_TICK) -> None:
        self._target: ProgressSink = getattr(sink, "target", sink)
        base = int(getattr(sink, "depth", 0) or 0)
        self._depth = base if depth is None else base + int(depth)
        self._title = title
        self._phase = phase or "progress"
        self._total = max(0, int(total or 0))
        self._bytes_total = max(0, int(bytes_total or 0))
        self._tick = max(0.0, float(tick or 0.0))
        self._done = 0
        self._bytes_done = 0
        self._current = current
        self._last = 0.0
        self._lock = threading.Lock()
        self._closed = False

    # ---- 生命周期 ---- #

    def __enter__(self) -> "Stage":
        self.update(force=True)     # 首帧：建轨 / 归零
        return self

    def __exit__(self, *exc: object) -> bool:
        self._finish()
        return False                # 异常照常上抛

    @property
    def depth(self) -> int:
        return self._depth

    # ---- 上报 ---- #

    def update(self, *, done: Optional[int] = None,
               total: Optional[int] = None,
               current: Optional[str] = None,
               bytes_done: Optional[int] = None,
               bytes_total: Optional[int] = None,
               force: bool = False) -> None:
        with self._lock:
            if self._closed:
                return
            if done is not None:
                self._done = int(done)
            if total is not None:
                self._total = max(0, int(total))
            if current is not None:
                self._current = current
            if bytes_done is not None:
                self._bytes_done = int(bytes_done)
            if bytes_total is not None:
                self._bytes_total = max(0, int(bytes_total))
        self._emit(force=force)

    def advance(self, n: int = 1, current: Optional[str] = None) -> None:
        """推进 ``n`` 步；到 100% 时强制发帧（不必等节流窗口）。"""
        with self._lock:
            if self._closed:
                return
            self._done += int(n)
            done = self._done
            final = self._total > 0 and done >= self._total
        self.update(done=done, current=current, force=final)

    def on_bytes(self, got: int) -> None:
        """``stream_to_file`` 的 ``on_bytes`` 回调：只更新字节轨。"""
        self.update(bytes_done=int(got))

    # ---- 嵌套 ---- #

    def sub_sink(self) -> ProgressSink:
        """下一层的 sink：手工上报的 ``Progress`` 会自动落到 depth+1。"""
        return ScopedSink(self._target, self._depth + 1)

    def child(self, title: str = "", total: int = 0, **kw) -> "Stage":
        """子阶段（depth+1）：``with st.child("单包", total=n) as item: ...``"""
        return Stage(self.sub_sink(), title, total, **kw)

    @property
    def sink(self) -> ProgressSink:
        """落在本层的 sink（交给只会 ``sink(Progress(...))`` 的代码）。"""
        return ScopedSink(self._target, self._depth)

    # ---- 内部 ---- #

    def _emit(self, force: bool = False) -> None:
        with self._lock:
            now = time.monotonic()
            if not force and self._tick > 0 \
                    and (now - self._last) < self._tick:
                return
            self._last = now
            p = Progress(
                phase=self._phase, done=self._done, total=self._total,
                bytes_done=self._bytes_done,
                bytes_total=self._bytes_total, current=self._current,
                depth=self._depth, title=self._title)

        try:
            self._target(p)
        except Exception:           # 渲染失败不得打断业务
            pass

    def _finish(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
        self._emit(force=True)
        try:
            # 收条帧带上最终数值：手工消费 Progress 的调用方（测试 / 适配器）
            # 也能从最后一帧拿到结果。
            self._target(Progress(
                phase="done", depth=self._depth, title=self._title,
                done=self._done, total=self._total,
                bytes_done=self._bytes_done, bytes_total=self._bytes_total,
                current=self._current))
        except Exception:
            pass


def stage(sink: ProgressSink, title: str = "", total: int = 0,
          **kw) -> Stage:
    """``with stage(ctx.progress, "标题", total=N) as st: ...``"""
    return Stage(sink, title, total, **kw)


# ---- 全局单例 ---- #

_hub: Optional[RichHub] = None
_hub_lock = threading.Lock()


def get_rich_hub() -> Optional[RichHub]:
    """惰性创建全局 hub；rich 不可用时返回 None。"""
    global _hub
    if not rich_available():
        return None
    with _hub_lock:
        if _hub is None:
            _hub = RichHub()
            atexit.register(_hub.stop)
        return _hub


__all__ = [
    # console
    "console", "err_console",
    # 日志
    "setup_logging", "get_logger", "set_output_stream", "get_output_console",
    "out", "ok", "info", "warn", "error",
    "markup_escape", "tree_marker",
    "ask_code",
    "ask_confirm",
    "capture_foreign_stderr",
    # 进度
    "Progress", "ProgressSink", "NullSink", "TeeSink",
    "as_sink", "default_sink", "stage", "Stage", "ScopedSink",
    # rich
    "RichHub", "RichSink", "get_rich_hub", "require_rich_hub",
    "rich_available",
]