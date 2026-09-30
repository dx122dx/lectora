# -*- coding: utf-8 -*-
"""统一 Markdown 层的**自写扩展**：脚注、任务列表（零新依赖）。

为什么自写而不是引 ``mdit-py-plugins``：

- 项目一贯「零新依赖」，而这两条能力的语法形态在本项目语料里是固定的
  （脚注数百处、任务列表极少），自写实现可控、可测；
- 将来若改用官方插件，只需替换 ``extract_footnotes`` 这一层，
  节点契约与三个渲染器都不用动。

实现方式（预处理 + 文本占位符，而不是往 markdown-it 里注册规则）：

1. ``extract_footnotes``：扫行，抽出 ``[^label]: 正文``（支持缩进续行与多段），
   把它们从正文里删掉并记住；
2. 正文里的 ``[^label]`` → 占位符 ``\\ue000<label>\\ue001``（markdown 语法不认这段
   字符，原样穿过 inline 解析），解析完再在 ``parser`` 里还原成脚注引用节点；
3. 定义正文用同一套解析递归解析成块，挂到文档末尾的 ``footnote_def`` 块上。

任务列表同理在 ``parser`` 的归一化阶段处理（``[ ] `` / ``[x] `` 前缀），
不需要动解析规则。
"""
from __future__ import annotations

import re

from ..core.console import get_logger

_log = get_logger("markdown.plugins")

__all__ = [
    "FN_OPEN", "FN_CLOSE", "fn_placeholder", "extract_footnotes",
    "split_footnote_placeholders",
]

# 占位符用私用区字符：不参与 markdown 语法，也不会与正文冲突
FN_OPEN = "\ue000"
FN_CLOSE = "\ue001"

_FN_DEF_RE = re.compile(r"^[ \t]{0,3}\[\^([^\]]+)\]:[ \t]*(.*)$")
_FENCE_RE = re.compile(r"^[ \t]{0,3}(`{3,}|~{3,})")
_FN_REF_RE = re.compile(r"\[\^([^\]\s]+)\]")


def fn_placeholder(label: str) -> str:
    return f"{FN_OPEN}{label}{FN_CLOSE}"


def split_footnote_placeholders(text: str) -> list[tuple[str, str]]:
    """把一段文本切成 ``[(kind, payload)]``：``text`` / ``ref``（label）。

    供 ``parser`` 把 markdown-it 的 ``text`` token 还原成
    「文本 + 脚注引用」两类行内节点。
    """
    out: list[tuple[str, str]] = []
    pos = 0
    for m in re.finditer(f"{FN_OPEN}([^\\ue001]*){FN_CLOSE}", text):
        if m.start() > pos:
            out.append(("text", text[pos:m.start()]))
        out.append(("ref", m.group(1)))
        pos = m.end()
    if pos < len(text):
        out.append(("text", text[pos:]))
    return out


def extract_footnotes(body: str) -> tuple[str, list[tuple[str, str]]]:
    """抽出 ``[^label]: 正文`` 定义。

    返回 ``(新正文, [(label, 定义正文)])``：

    - 定义行连同其缩进续行一起从正文里移除；同一 label 重复定义时保留第一条；
    - 代码围栏（``` / ~~~）内部不扫描；
    - 引用行 ``[^label]`` → 占位符，交给解析器还原。
    """
    lines = (body or "").splitlines()
    out_lines: list[str] = []
    out_fence: list[bool] = []          # 与 out_lines 平行：该行是否在代码围栏内
    defs: list[tuple[str, str]] = []
    seen: set[str] = set()
    in_fence = False
    fence = ""

    def _keep(line: str) -> None:
        out_lines.append(line)
        out_fence.append(in_fence)

    i = 0
    n = len(lines)
    while i < n:
        line = lines[i]
        m_fence = _FENCE_RE.match(line)
        if m_fence:
            token = m_fence.group(1)
            if not in_fence:
                in_fence, fence = True, token[0]
            elif token[0] == fence:
                in_fence = False
            _keep(line)
            i += 1
            continue

        m = None if in_fence else _FN_DEF_RE.match(line)
        if m is None:
            _keep(line)
            i += 1
            continue

        label, first = m.group(1), m.group(2)
        chunks = [first]
        i += 1
        # 续行：缩进 ≥ 2 个空格 / 1 个 tab（CommonMark 的懒续行不做支持，够用语料）
        while i < n:
            nxt = lines[i]
            if not nxt.strip():
                chunks.append("")
                i += 1
                # 空行后若下一行不再缩进，则定义结束（把空行还回去）
                if i < n and not re.match(r"^([ \t]{2,}|\t)", lines[i]):
                    break
                continue
            if re.match(r"^([ \t]{2,}|\t)", nxt):
                chunks.append(re.sub(r"^[ \t]{1,4}", "", nxt))
                i += 1
                continue
            break
        text = "\n".join(chunks).strip("\n")
        if label not in seen:
            seen.add(label)
            defs.append((label, text))
        # 定义整体搬走，留一个空行维持块分隔
        out_lines.append("")
        out_fence.append(False)

    labels = {label for label, _ in defs}
    new_body = "\n".join(
        _replace_refs(line, labels, in_fence_flag)
        for line, in_fence_flag in zip(out_lines, out_fence))
    _log.debug("extract_footnotes 抽取 %d 条脚注定义", len(defs))
    return new_body, defs


def _replace_refs(line: str, labels: set[str], in_fence: bool) -> str:
    """把 ``[^label]`` 换成占位符（只替换**有定义**的 label）。

    跳过代码围栏内部，并按反引号把行切成「代码段 / 普通段」，只改普通段 ——
    避免把代码里的 ``[^1]`` 当成引用（那会在渲染时变成奇怪的数字脚注）。
    行内代码跨行是极少数情况，这里按行近似处理。
    """
    if in_fence or FN_OPEN in line or "[^" not in line:
        return line
    parts = line.split("`")
    for idx in range(0, len(parts), 2):        # 偶数段在代码之外
        seg = parts[idx]
        if "[^" not in seg:
            continue
        parts[idx] = _FN_REF_RE.sub(
            lambda mm: (fn_placeholder(mm.group(1))
                        if mm.group(1) in labels else mm.group(0)),
            seg,
        )
    return "`".join(parts)
