# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""``ask_code``：人工核对码（终端打印号码 + 要求手敲同一个号码）。

- 非交互 stdin → 拒绝（fail-closed，与 ``ask_confirm`` 一致）；
- 输入与 ``code`` 严格相等（允许首尾空白）→ 放行；
- 输入错误 / ``n`` / 回车 / EOF → 拒绝（**错即拒绝**）。
"""
from __future__ import annotations

import contextlib

import pytest
from rich.progress import ProgressColumn

from lectora.utils import console as _c

CODE = "123456"


@pytest.fixture
def tty(monkeypatch):
    """把 stdin 伪装成 TTY（过 ask_code 的第一道门）。"""
    monkeypatch.setattr(_c.sys.stdin, "isatty", lambda: True)


@pytest.fixture(autouse=True)
def _global_hub_first():
    """先建全局 RichHub（真实 console），消除用例顺序依赖。

    ``get_rich_hub()`` 是**惰性创建**：首次调用会用当时的
    ``get_output_console()`` 构 rich ``Progress``。本文件多个用例把
    ``get_output_console`` 换成假 console（``_Recorder`` / ``_GbkConsole``），
    而 rich ``Progress`` 要 ``console.get_time`` —— 假 console 没有；若惰性
    创建恰在那些用例里首次发生，就会 AttributeError（随机取决于 xdist 分片）。
    这里先建好（真实 console），后续用例只复用这个单例。
    """
    _c.get_rich_hub()


def _feed(monkeypatch, answer: str) -> None:
    monkeypatch.setattr("builtins.input", lambda prompt="": answer)


class TestAskCode:
    def test_non_tty_denied(self, monkeypatch):
        monkeypatch.setattr(_c.sys.stdin, "isatty", lambda: False)
        assert _c.ask_code("标题", ["说明行"], CODE) is False

    def test_match_allowed(self, tty, monkeypatch):
        _feed(monkeypatch, CODE)
        assert _c.ask_code("标题", ["说明行"], CODE) is True

    def test_match_with_whitespace(self, tty, monkeypatch):
        _feed(monkeypatch, "  123456  ")
        assert _c.ask_code("标题", ["说明行"], CODE) is True

    def test_wrong_code_denied(self, tty, monkeypatch):
        _feed(monkeypatch, "654321")
        assert _c.ask_code("标题", ["说明行"], CODE) is False

    def test_n_denied(self, tty, monkeypatch):
        _feed(monkeypatch, "n")
        assert _c.ask_code("标题", ["说明行"], CODE) is False

    def test_empty_denied(self, tty, monkeypatch):
        _feed(monkeypatch, "")
        assert _c.ask_code("标题", [], CODE) is False

    def test_eof_denied(self, tty, monkeypatch):
        def boom(prompt=""):
            raise EOFError

        monkeypatch.setattr("builtins.input", boom)
        assert _c.ask_code("标题", [], CODE) is False

    def test_keyboard_interrupt_denied(self, tty, monkeypatch):
        def boom(prompt=""):
            raise KeyboardInterrupt

        monkeypatch.setattr("builtins.input", boom)
        assert _c.ask_code("标题", [], CODE) is False


class _Recorder:
    """接住 ``get_output_console().print`` 的输出（不写真实 stdout）。"""

    def __init__(self) -> None:
        self.lines: list[str] = []

    def print(self, *args, **_kw) -> None:
        self.lines.append(" ".join(str(a) for a in args))


class TestAskCodeShown:
    """``shown`` 只管**控制台是否打印**核对码（浏览器窗口始终显示）。"""

    def test_shown_true_prints_code(self, tty, monkeypatch):
        rec = _Recorder()
        monkeypatch.setattr(_c, "get_output_console", lambda: rec)
        _feed(monkeypatch, CODE)
        assert _c.ask_code("标题", ["说明行"], CODE) is True
        assert CODE in "\n".join(rec.lines)

    def test_shown_false_hides_code(self, tty, monkeypatch):
        rec = _Recorder()
        monkeypatch.setattr(_c, "get_output_console", lambda: rec)
        _feed(monkeypatch, CODE)
        assert _c.ask_code("标题", ["说明行"], CODE, shown=False) is True
        text = "\n".join(rec.lines)
        assert CODE not in text
        assert "未在控制台显示" in text

    def test_prompt_mentions_digit_count(self, tty, monkeypatch):
        rec = _Recorder()
        monkeypatch.setattr(_c, "get_output_console", lambda: rec)
        prompts: list[str] = []

        def fake_input(prompt=""):
            prompts.append(prompt)
            return "1234"

        monkeypatch.setattr("builtins.input", fake_input)
        assert _c.ask_code("标题", [], "1234") is True
        assert "4 位数字" in prompts[0]


class TestAskPausesProgress:
    """询问期间必须收起 rich 进度条。

    后台导出线程还在跑时，Live 每秒重绘几次会把刚打印的询问行盖掉 ——
    用户看到的是「询问窗口被静默隐藏」（以为卡住了）。``print`` 钩子只在
    打印那一刻收起，等输入的那段时间得整段暂停。
    """

    class _StubHub:
        def __init__(self) -> None:
            self.entered = 0
            self.exited = 0

        @contextlib.contextmanager
        def paused(self):
            self.entered += 1
            try:
                yield
            finally:
                self.exited += 1

    @staticmethod
    def _stub(monkeypatch) -> "_StubHub":
        stub = TestAskPausesProgress._StubHub()
        monkeypatch.setattr(_c, "get_rich_hub", lambda: stub)
        return stub

    def test_ask_code_pauses(self, tty, monkeypatch):
        stub = self._stub(monkeypatch)
        _feed(monkeypatch, CODE)
        assert _c.ask_code("标题", [], CODE) is True
        assert (stub.entered, stub.exited) == (1, 1)

    def test_ask_confirm_pauses(self, tty, monkeypatch):
        stub = self._stub(monkeypatch)
        _feed(monkeypatch, "y")
        assert _c.ask_confirm("继续？") is True
        assert (stub.entered, stub.exited) == (1, 1)

    def test_resumed_even_on_eof(self, tty, monkeypatch):
        """输入被中断（EOF / Ctrl-C）也要把进度条放回去。"""
        stub = self._stub(monkeypatch)

        def boom(prompt=""):
            raise EOFError

        monkeypatch.setattr("builtins.input", boom)
        assert _c.ask_code("标题", [], CODE) is False
        assert stub.exited == 1

    def test_no_hub_is_noop(self, tty, monkeypatch):
        """没 hub（rich 不可用 / 尚未创建）时询问照常。"""
        monkeypatch.setattr(_c, "get_rich_hub", lambda: None)
        _feed(monkeypatch, CODE)
        assert _c.ask_code("标题", [], CODE) is True

    def test_hub_paused_roundtrip(self):
        """真起一次 Live：进去收起、出来恢复。"""
        hub = _c.RichHub()
        with hub.paused():                     # 没在跑 → 空操作
            assert hub._started is False
        hub.report("t", _c.Progress(phase="scan", done=1, total=2))
        assert hub._started is True
        with hub.paused():
            assert hub._started is False
        assert hub._started is True
        hub.stop()


class TestHubProgressMode:
    """进度条模式判定：**count（有计数）优先** —— 与 Progress.percent 一致。

    回归守卫：曾以 bytes 优先，「既报分包总数又顺带报已下字节」的插件
    （sudugu 的 TXT 分包下载，端点无 Content-Length）会被判成 bytes 模式：
    bytes_total 缺失 → 进度条 indeterminate、永不标记完成。
    """

    def test_count_wins_when_both_present(self):
        hub = _c.RichHub()
        try:
            hub.report("s", _c.Progress(phase="download", done=1, total=4,
                                        bytes_done=1024))
            assert hub._task_mode[("s", 0)] == "count"
        finally:
            hub.stop()

    def test_bytes_only_still_bytes(self):
        hub = _c.RichHub()
        try:
            hub.report("s", _c.Progress(phase="download", bytes_done=1024,
                                        bytes_total=4096))
            assert hub._task_mode[("s", 0)] == "bytes"
        finally:
            hub.stop()

    def test_final_frame_marks_complete(self):
        hub = _c.RichHub()
        try:
            hub.report("s", _c.Progress(phase="download", done=4, total=4,
                                        bytes_done=1024))
            tid = hub._tasks[("s", 0)]
            task = hub._task_by_id(tid)
            assert task is not None
            assert task.completed == task.total == 4
        finally:
            hub.stop()


class TestHubLanes:
    """同一 source 可并存多条轨道：深层在上、主轨在下；收条按层。"""

    @staticmethod
    def _hub() -> "_c.RichHub":
        return _c.RichHub()

    def test_lanes_coexist_deep_on_top(self):
        hub = self._hub()
        try:
            hub.report("s", _c.Progress(phase="download", done=1, total=4,
                                        title="总体"))
            hub.report("s", _c.Progress(phase="download", bytes_done=10,
                                        depth=1, title="单包"))
            assert [t.description for t in hub._progress.tasks] == \
                ["s · 单包", "s · 总体"]
            assert set(hub._tasks) == {("s", 0), ("s", 1)}
        finally:
            hub.stop()

    def test_lane_done_keeps_main(self):
        hub = self._hub()
        try:
            hub.report("s", _c.Progress(phase="download", done=1, total=4,
                                        title="总体"))
            hub.report("s", _c.Progress(phase="download", bytes_done=10,
                                        depth=1, title="单包"))
            hub.finish_lane("s", 1)
            assert set(hub._tasks) == {("s", 0)}
        finally:
            hub.stop()

    def test_lane_does_not_override_main(self):
        """子轨的字节数不能串到主轨（状态已归任务门面，这里只验渲染）。"""
        hub = self._hub()
        try:
            hub.report("s", _c.Progress(phase="download", done=1, total=4))
            hub.report("s", _c.Progress(phase="download", bytes_done=999,
                                        depth=1))
            task = hub._task_by_id(hub._tasks[("s", 0)])
            assert task is not None
            assert (task.completed, task.total) == (1, 4)
        finally:
            hub.stop()


class TestEtaColumn:
    """剩余时间只在对得上号时显示：算不出就留空，不画 ``--:--:--``。"""

    def test_fmt_eta_unknown_is_blank(self):
        assert _c._fmt_eta(None) == ""
        assert _c._fmt_eta(0) == "0:00:00"
        assert _c._fmt_eta(3661) == "1:01:01"

    def test_indeterminate_task_hides_eta(self):
        hub = _c.RichHub()
        try:
            hub.report("s", _c.Progress(phase="download", done=1))
            task = hub._task_by_id(hub._tasks[("s", 0)])
            assert task is not None
            col = hub._progress.columns[-1]
            assert isinstance(col, ProgressColumn)
            assert str(col.render(task)) == ""
        finally:
            hub.stop()


class TestAskBlockLayout:
    """统一版式：空行 + 黄色标题 + 说明行**原样**输出（不再统一加缩进）。"""

    def test_code_lines_printed_verbatim(self, tty, monkeypatch):
        rec = _Recorder()
        monkeypatch.setattr(_c, "get_output_console", lambda: rec)
        _feed(monkeypatch, CODE)
        lines = ["[bold]权限组：[/bold]",
                 "[cyan]▸[/cyan] [bold]阅读正文与目录[/bold]",
                 "    [cyan]▸[/cyan] [dim]get://content/**[/dim]"]
        assert _c.ask_code("申请访问资源？", lines, CODE) is True
        assert rec.lines[0] == ""                    # 先空一行
        assert rec.lines[1] == "[yellow]申请访问资源？[/yellow]"   # 标题
        assert rec.lines[2:5] == lines               # 说明行原样（标记保留）
        assert "核对码" in rec.lines[5]

    def test_confirm_uses_same_layout(self, tty, monkeypatch):
        rec = _Recorder()
        monkeypatch.setattr(_c, "get_output_console", lambda: rec)
        monkeypatch.setattr("builtins.input", lambda prompt="": "y")
        lines = ["[cyan]▸[/cyan] [bold]阅读正文与目录[/bold]"]
        assert _c.ask_confirm("申请访问资源？", lines) is True
        assert rec.lines == ["", "[yellow]申请访问资源？[/yellow]",
                            "[cyan]▸[/cyan] [bold]阅读正文与目录[/bold]"]

    def test_bad_markup_falls_back_to_plain(self, tty, monkeypatch):
        """非法 rich 标记不能打断询问（退回纯文本，核对照常完成）。"""
        seen: list[str] = []

        class Boom(_Recorder):
            def print(self, *args, **kw):
                if kw.get("markup", True):
                    raise RuntimeError("bad markup")
                seen.append(" ".join(str(a) for a in args))

        monkeypatch.setattr(_c, "get_output_console", lambda: Boom())
        _feed(monkeypatch, CODE)
        assert _c.ask_code("标题", ["[坏标记"], CODE) is True
        assert "[坏标记" in seen


class TestMarkupEscape:
    def test_escapes_tag_like_brackets(self):
        """rich 只把 ``[a-z#/@…]`` 当标记，这类方括号必须转义。"""
        assert _c.markup_escape("[bold]x") == "\\[bold]x"

    def test_plain_text_unchanged(self):
        assert _c.markup_escape("阅读正文") == "阅读正文"
        assert _c.markup_escape("阅读[实验]") == "阅读[实验]"   # 非标记，无需转义


class _GbkConsole:
    """模拟 GBK 码页控制台：编不出来的字符让 print 抛 UnicodeEncodeError。"""

    encoding = "gbk"

    def __init__(self) -> None:
        self.lines: list[str] = []

    def print(self, text: str = "", **kw) -> None:
        (text or "").encode(self.encoding)      # 编不出 → UnicodeEncodeError
        self.lines.append(text or "")


class TestEncodingFallback:
    """码页编不出某个字符时：换成 ``?`` 保住整行，绝不抛错打断询问。"""

    def test_unencodable_char_degraded(self, tty, monkeypatch):
        con = _GbkConsole()
        monkeypatch.setattr(_c, "get_output_console", lambda: con)
        _feed(monkeypatch, CODE)
        lines = ["[cyan]▸[/cyan] [dim]x[/dim]"]        # ▸ 在 GBK 里编不出
        assert _c.ask_code("标题", lines, CODE) is True
        assert "[cyan]?[/cyan] [dim]x[/dim]" in con.lines      # 编不出的 → ?
        assert any("标题" in ln for ln in con.lines)           # 编得出的照常


class _Enc:
    """只带 encoding 的假 Console（tree_marker 探测码页用）。"""

    def __init__(self, enc: str) -> None:
        self.encoding = enc


class TestTreeMarker:
    def test_utf8_uses_triangle(self, monkeypatch):
        monkeypatch.setattr(_c, "get_output_console", lambda: _Enc("utf-8"))
        assert _c.tree_marker() == "▸"

    def test_gbk_falls_back_to_diamond(self, monkeypatch):
        monkeypatch.setattr(_c, "get_output_console", lambda: _Enc("gbk"))
        assert _c.tree_marker() == "◆"

    def test_ascii_falls_back_to_dash(self, monkeypatch):
        monkeypatch.setattr(_c, "get_output_console", lambda: _Enc("ascii"))
        assert _c.tree_marker() == "-"


class TestSemanticHelpersEscapeMarkup:
    """``ok/info/warn/error`` 必须转义外部文本（否则 MarkupError / 样式注入）。"""

    def _capture(self, monkeypatch) -> list[str]:
        seen: list[str] = []
        monkeypatch.setattr(_c.console, "print",
                            lambda text, **kw: seen.append(text))
        monkeypatch.setattr(_c.err_console, "print",
                            lambda text, **kw: seen.append(text))
        return seen

    def test_tags_escaped(self, monkeypatch):
        seen = self._capture(monkeypatch)
        _c.ok("正文 [b]不完整")
        _c.info("[quote]引用[/quote]")
        _c.error("[red]x[/red]")
        assert len(seen) == 3
        assert all("\\[" in t for t in seen)

    def test_unterminated_bracket_does_not_raise(self, monkeypatch):
        """未闭合的 `[` 不是 rich 标记 —— 原样打印，不得抛 MarkupError。"""
        seen = self._capture(monkeypatch)
        _c.warn("[bad")
        assert seen and "[bad" in seen[0]

    def test_markup_escape_idempotent_for_plain(self):
        assert _c.markup_escape("第12章 决战（上）") == "第12章 决战（上）"
