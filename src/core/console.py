# -*- coding: utf-8 -*-
"""统一控制台：日志 + 进度 + rich Live 状态。

合并原 ``log`` / ``progress`` / ``rich_sink`` 三个模块——它们共享同一个
``err_console``（rich Console），日志要暂停 Live、进度要恢复 Live、
``set_error`` 要写状态，三方互相耦合，拆文件只能跨文件调私有成员。

公开 API 与旧模块一一对应：

    日志：      console / err_console / setup_logging / get_logger /
                out / ok / info / warn / error / progress_write
    进度：      Progress / ProgressSink / NullSink / ConsoleSink /
                TeeSink / as_sink / default_sink
    Rich：      RichHub / RichSink / get_rich_hub / rich_available

命名沿用旧名以最大程度减少下游改动。
"""
from __future__ import annotations

import atexit
import logging
import os
import sys
import threading
import time
from dataclasses import dataclass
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
    except (UnicodeEncodeError, LookupError):
        pass
    out: list[str] = []
    for ch in text:
        try:
            ch.encode(enc)
        except (UnicodeEncodeError, LookupError):
            out.append("?")
        else:
            out.append(ch)
    return "".join(out)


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


def ask_confirm(title: str, lines: Optional[list[str]] = None) -> bool:
    """通用 y/N 询问。非交互 stdin → False（fail-closed）。"""
    if not sys.stdin.isatty():
        _safe_print(err_console,
                    f"[yellow]  ⚠ {title}（stdin 非交互，已拒绝）[/yellow]")
        return False
    # 与日志 / 进度条同流：rich Live 的 print 钩子会先收起进度条再打印，
    # 避免询问与进度条互相覆盖（用别的 Console 会各写各的、排版错乱）。
    target = get_output_console()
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
    # 与日志 / 进度条同流（同 ask_confirm：避免与 rich Live 互相覆盖）
    target = get_output_console()
    _ask_head(target, title, lines)
    if shown:
        _safe_print(target, "[bold]浏览器窗口显示的核对码："
                           f"[cyan]{code}[/cyan][/bold]")
    else:
        _safe_print(target,
                    "[dim]（核对码未在控制台显示，请看浏览器窗口）[/dim]")
    try:
        answer = input(f"请输入浏览器显示的 {len(code)} 位数字（n 取消）：").strip()
    except (EOFError, KeyboardInterrupt):
        _safe_print(target)
        return False
    if answer == code:
        return True
    _safe_print(target, "[yellow]  核对码不一致，已拒绝授权。[/yellow]")
    return False


def progress_write(line: str) -> None:
    """原地进度行（\\r 风格），绕过 rich 直接写 stdout。

    仅作为 rich 不可用时的最后兜底；新代码应优先使用 RichHub。
    """
    sys.stdout.write(line)
    sys.stdout.flush()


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


def _fmt_time(sec: float) -> str:
    s = int(max(sec, 0))
    if s < 60:
        return f"{s}s"
    if s < 3600:
        return f"{s // 60}m{s % 60}s"
    return f"{s // 3600}h{(s % 3600) // 60}m"


class ConsoleSink:
    """手写控制台渲染（rich 缺失时的降级实现）。

    速度用 EMA 平滑，避免首个事件时 elapsed≈0 导致的速度虚高。
    """

    _EMA_ALPHA = 0.4
    _SAMPLE_MIN_DT = 0.3

    def __init__(self, prefix: str = "   ", interval: float = 0.15) -> None:
        self.prefix = prefix
        self.interval = interval
        self._last_print = 0.0
        self._line_open = False
        self._phase = ""
        self._start = time.monotonic()
        self._last_done = 0
        self._last_bytes = 0
        self._last_speed_ts = 0.0
        self._speed_bytes_ema = 0.0
        self._speed_done_ema = 0.0

    def __call__(self, p: Progress) -> None:
        if p.phase in ("info", "done"):
            self._close_line()
            if p.message:
                progress_write(f"{self.prefix}{p.message}\n")
            self._start = time.monotonic()
            self._phase = ""
            self._reset_speed(None)
            return

        if p.phase != self._phase:
            self._close_line()
            self._phase = p.phase
            self._start = time.monotonic()
            self._last_print = 0.0
            self._reset_speed(p)

        now = time.monotonic()
        self._update_speed(p, now)
        if not p.is_final() and now - self._last_print < self.interval:
            return
        self._last_print = now
        self._render(p)

    def _reset_speed(self, p: Optional[Progress]) -> None:
        self._last_done = p.done if p else 0
        self._last_bytes = p.bytes_done if p else 0
        self._last_speed_ts = time.monotonic()
        self._speed_bytes_ema = 0.0
        self._speed_done_ema = 0.0

    def _update_speed(self, p: Progress, now: float) -> None:
        dt = now - self._last_speed_ts
        if dt < self._SAMPLE_MIN_DT:
            return
        a = self._EMA_ALPHA
        if p.bytes_done > self._last_bytes:
            inst = (p.bytes_done - self._last_bytes) / dt
            self._speed_bytes_ema = (inst if self._speed_bytes_ema <= 0
                                     else (1 - a) * self._speed_bytes_ema + a * inst)
        if p.done > self._last_done:
            inst = (p.done - self._last_done) / dt
            self._speed_done_ema = (inst if self._speed_done_ema <= 0
                                    else (1 - a) * self._speed_done_ema + a * inst)
        self._last_bytes = p.bytes_done
        self._last_done = p.done
        self._last_speed_ts = now

    def _close_line(self) -> None:
        if self._line_open:
            progress_write("\n")
            self._line_open = False

    def _render(self, p: Progress) -> None:
        line = self._format(p)
        if not line:
            return
        progress_write(f"\r{self.prefix}{line}")
        self._line_open = True

    def _format(self, p: Progress) -> str:
        parts: list[str] = []
        if p.message:
            parts.append(p.message)
        if p.total > 0:
            parts.append(f"{p.done}/{p.total} ({p.percent() * 100:.1f}%)")
        elif p.done:
            parts.append(str(p.done))
        if p.bytes_done:
            parts.append(f"{p.bytes_done / 1048576:.1f} MB")
        if p.bytes_total:
            parts.append(f"/ {p.bytes_total / 1048576:.1f} MB")
        if p.bytes_done and self._speed_bytes_ema > 0:
            parts.append(f"{self._speed_bytes_ema / 1048576:.2f} MB/s")
        elif p.done and self._speed_done_ema > 0:
            parts.append(f"{self._speed_done_ema:.1f} 项/s")
        if (p.bytes_total > p.bytes_done > 0
                and self._speed_bytes_ema > 0 and not p.is_final()):
            remain = (p.bytes_total - p.bytes_done) / self._speed_bytes_ema
            parts.append(f"剩余 {_fmt_time(remain)}")
        elif (p.total > p.done > 0
              and self._speed_done_ema > 0 and not p.is_final()):
            remain = (p.total - p.done) / self._speed_done_ema
            parts.append(f"剩余 {_fmt_time(remain)}")
        if p.current:
            cur = p.current if len(p.current) <= 40 else "…" + p.current[-39:]
            parts.append(cur)
        return " ".join(parts)


def default_sink(name: str = "进度") -> ProgressSink:
    """返回默认 sink：rich 可用时用 RichHub，否则用 ConsoleSink。"""
    hub = get_rich_hub()
    if hub is not None:
        return hub.make_sink(name)
    return ConsoleSink()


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


def _fmt_bytes(n: float) -> str:
    if n < 1024:
        return f"{int(n)} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} kB"
    if n < 1024 * 1024 * 1024:
        return f"{n / 1048576:.1f} MB"
    return f"{n / 1073741824:.2f} GB"


def _build_progress(target: Console):
    from rich.progress import BarColumn
    from rich.progress import Progress as RichProgress
    from rich.progress import (ProgressColumn, TaskProgressColumn, TextColumn,
                               TimeRemainingColumn)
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

    return RichProgress(
        TextColumn("[bold blue]{task.description}"),
        BarColumn(bar_width=None),
        TaskProgressColumn(),
        _AdaptiveSizeColumn(),
        _AdaptiveSpeedColumn(),
        TimeRemainingColumn(),
        console=target,            # 与日志同流，避免 Live 与日志互相覆盖
        transient=False,
        refresh_per_second=30,
        speed_estimate_period=20.0,
    )


class _InfoEvent:
    """给 _record_progress_locked 用的伪 Progress。"""
    __slots__ = ("phase", "message", "done", "total", "bytes_done",
                 "bytes_total", "current")

    def __init__(self, message: str) -> None:
        self.phase = "info"
        self.message = message
        self.done = 0
        self.total = 0
        self.bytes_done = 0
        self.bytes_total = 0
        self.current = ""


class RichHub:
    """全进程进度条中枢：一个 rich.Progress，多 source × 多 phase task。"""

    def __init__(self) -> None:
        try:
            from rich.text import Text
        except ImportError as e:
            raise RuntimeError("rich 未安装；请 pip install rich") from e

        self._Text = Text
        self._progress = _build_progress(get_output_console())
        self._tasks: dict[tuple, "TaskID"] = {}
        self._task_mode: dict[tuple, str] = {}
        self._current_phase: dict[str, str] = {}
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

        with self._lock:
            self._record_progress_locked(name, p)

        with self._lock:
            last_phase = self._current_phase.get(name)
            if last_phase and last_phase != phase:
                old_tid = self._tasks.pop((name, last_phase), None)
                self._task_mode.pop((name, last_phase), None)
                if old_tid is not None:
                    try:
                        self._progress.remove_task(old_tid)
                    except Exception:
                        pass
            self._current_phase[name] = phase

        if p.bytes_total > 0 or p.bytes_done > 0:
            mode = "bytes"
            total: Optional[int] = p.bytes_total if p.bytes_total > 0 else None
            completed: Optional[int] = p.bytes_done
        elif p.total > 0 or p.done > 0:
            mode = "count"
            total = p.total if p.total > 0 else None
            completed = p.done
        else:
            mode = "count"
            total = None
            completed = None

        with self._lock:
            tid = self._tasks.get((name, phase))
            cur_mode = self._task_mode.get((name, phase))
            # mode 在 rich 里创建时锁死；若本次判定与首次不同，
            # 删除旧 task 重建（completed 会随后续 update 恢复）。
            if tid is None or (cur_mode is not None and cur_mode != mode):
                if tid is not None:
                    try:
                        self._progress.remove_task(tid)
                    except Exception:
                        pass
                desc = f"{name} · {phase}"
                tid = self._progress.add_task(desc, total=total, mode=mode)
                self._tasks[(name, phase)] = tid
                self._task_mode[(name, phase)] = mode

        if completed is None:
            return
        self._progress.update(tid, completed=completed, total=total)

    def finish(self, name: str) -> None:
        """移除该 source 的全部 task；若已无任何 task，停止 Live 以清除屏幕。"""
        _log.debug("finish name=%s", name)
        with self._lock:
            keys = [k for k in self._tasks if k[0] == name]
            tids = [self._tasks.pop(k) for k in keys]
            for k in keys:
                self._task_mode.pop(k, None)
            self._current_phase.pop(name, None)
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
            self._hub.finish(self._name)
            return
        self._hub.report(self._name, p)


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
    "out", "ok", "info", "warn", "error", "progress_write",
    "markup_escape", "tree_marker",
    "ask_code",
    "ask_confirm",
    # 进度
    "Progress", "ProgressSink", "NullSink", "ConsoleSink", "TeeSink",
    "as_sink", "default_sink",
    # rich
    "RichHub", "RichSink", "get_rich_hub", "rich_available",
]