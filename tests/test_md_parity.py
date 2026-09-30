# -*- coding: utf-8 -*-
"""不退化守门：新渲染 vs 升级前的参考实现（逐项对照）。

三条对照：

1. **HTML**：与 Python-Markdown（``extra`` + ``sane_lists``，升级前的解析器）
   比「可见文字」—— 标签剥掉后必须一致，确保换解析器没丢内容 / 没串行。
   唯一有意为之的差异是图题（``figcaption``），比较前先摘掉；
2. **纯文本**：新 TXT 渲染器与旧剥壳（``md_to_text``）比「词条没丢」，
   差异只允许出现在结构标记（列表标记 / 制表符 / 图片占位）；
3. **DOCX**：导出物里必须**没有**字面 markdown 标记（``&gt;`` 引用、``| --- |``
   表格），且表格 / 超链接是真实 Word 结构 —— 升级前是行级原文照抄。

另外守一条收敛不变式：**图片预热集合 == 渲染器真正输出的图片数**
（``collect_images`` 与渲染同源解析，不会出现「预热了渲染不认」）。
"""
from __future__ import annotations

import html as _html
import re
import zipfile

import markdown as py_markdown

from src.content.frontmatter import md_to_text
from src.markdown import (collect_images, offline_image, parse, parse_safe,
                          render_html, render_text)

# 语料形态取样：标题 / 粗斜体 / 引用（搬运帖）/ 表格 / 列表 / 代码块 /
# 链接 / 图片 / 原始 HTML
SAMPLE = """# 卷首

《临高启明》同人作品**《天变崇祯二年》**版权归原作者所有。

搬运者注：以下为 **整理版**，*仅供参考*。

> 第一行引用
> 第二行引用

| 字段 | 内容 |
| --- | --- |
| 作者 | 真红骑士 |
| 状态 | 已转载 |

- 要点一
- 要点二

```py
print("code, not table | pipe")
```

段落里的 [外链](https://example.com/a) 与 ![插图](get://assets/cache/x.png)。
"""


def _visible_text(html_text: str) -> str:
    """HTML → 可见文字（剥标签 + 反转义 + 归并空白）。"""
    text = re.sub(r"<[^>]+>", " ", html_text)
    text = _html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def _without_captions(html_text: str) -> str:
    """摘掉图题：``figcaption`` 是本轮**有意新增**的可见文字。"""
    return re.sub(r"<figcaption>.*?</figcaption>", "", html_text)


class _NullStore:
    def local(self, src, token="", *, allow_download=True):
        return None


class _HitStore:
    """图片全部命中（渲染成 <img>，与参考实现同形，便于比较可见文字）。"""

    def local(self, src, token="", *, allow_download=True):
        return type("A", (), {"as_file_url": lambda self: "file:///tmp/x.png"})()


# --------------------------------------------------------------------------- #
# 1. HTML：与 Python-Markdown 比可见文字
# --------------------------------------------------------------------------- #

def test_html_visible_text_matches_python_markdown():
    reference = py_markdown.Markdown(extensions=["extra", "sane_lists"],
                                     output_format="html").convert(SAMPLE)
    new = render_html(parse(SAMPLE), images=offline_image(_HitStore()))
    assert _visible_text(_without_captions(new)) == _visible_text(reference)


def test_caption_is_the_only_added_visible_text():
    """图题只在有 alt 时出现，且内容就是 alt（不是路径 / 不是 title）。"""
    out = render_html(parse("![插图](get://assets/cache/x.png)"),
                      images=offline_image(_HitStore()))
    assert "<figcaption>插图</figcaption>" in out
    assert "cache/x.png" not in out.split("<figcaption>")[1]


def test_html_no_literal_markup_leftovers():
    out = render_html(parse(SAMPLE), images=offline_image(_NullStore()))
    assert "<table>" in out and "<blockquote>" in out
    assert "| --- |" not in out                 # 表格不再是字面管道行
    assert "&gt; 第一行引用" not in out           # 引用标记已被结构吃掉
    assert "**整理版**" not in out               # 粗体不再是字面星号
    assert "<strong>整理版</strong>" in out
    assert 'class="language-py"' in out
    # CJK 相邻强调的补救：升级前 Python-Markdown 认得，新实现也不许露出星号
    assert "<strong>《天变崇祯二年》</strong>" in out


# --------------------------------------------------------------------------- #
# 2. 纯文本：新渲染 vs 旧剥壳（词条不丢）
# --------------------------------------------------------------------------- #

def test_text_covers_same_words_as_legacy():
    new = render_text(parse(SAMPLE))
    old = md_to_text(SAMPLE)
    for probe in ("卷首", "搬运者注", "整理版", "第一行引用", "第二行引用",
                  "作者", "真红骑士", "状态", "已转载", "要点一", "要点二",
                  "print", "外链", "插图"):
        assert probe in new, probe
        assert probe in old, probe


def test_text_differences_are_structural_only():
    """差异只应是结构标记：旧版字面表格 / 裸链接，新版制表符 / 仅文字。"""
    new = render_text(parse(SAMPLE))
    assert "| --- |" not in new                 # 表格 → 制表符
    assert "https://example.com/a" not in new   # 链接 → 只留文字
    assert "[图片：插图]" in new


# --------------------------------------------------------------------------- #
# 3. DOCX：不许再有字面 markdown 标记
# --------------------------------------------------------------------------- #

def test_docx_has_no_literal_markup(tmp_path):
    from docx import Document

    from src.markdown.docx import DocxRenderer, DocxStyle, table_factory

    doc = Document()
    renderer = DocxRenderer(add_para=doc.add_paragraph,
                            table_factory=table_factory(doc),
                            load_image=lambda src: None,
                            style=DocxStyle())
    renderer.render(parse_safe(SAMPLE))
    path = tmp_path / "parity.docx"
    doc.save(str(path))

    with zipfile.ZipFile(path) as zf:
        xml = zf.read("word/document.xml").decode("utf-8")

    assert "&gt;" not in xml                    # 引用标记不再原文照抄
    assert "| --- |" not in xml                 # 表格不再是字面管道行
    assert "w:tbl" in xml                       # 真表格
    assert "w:hyperlink" in xml                 # 真超链接
    assert "[图片：插图]" in xml                 # 缺图占位
    # 代码块里的管道符必须原样保留（不能误判成表格）
    assert "code, not table | pipe" in xml


# --------------------------------------------------------------------------- #
# 4. 收敛不变式：预热集合 == 渲染出的图片数
# --------------------------------------------------------------------------- #

def test_image_warming_matches_rendered_images():
    refs = collect_images(parse_safe(SAMPLE))
    assert [r[1] for r in refs] == ["get://assets/cache/x.png"]

    out = render_html(parse_safe(SAMPLE), images=offline_image(_NullStore()))
    rendered = out.count("<img") + out.count('class="img-missing"')
    assert rendered == len(refs)
