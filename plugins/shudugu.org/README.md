# 速读谷（shudugu.org）数据源插件

插件本身**不预置任何书**（`sources.json` 是空数组），书目由使用者自行配置：
一条 source = 一本书。

## 站点事实（2026-09-24 实测）

| 用途 | URL 形态 |
| --- | --- |
| 书籍页 | `https://www.suduguu.com/<bookid>/`（旧域名 301 到现行域名） |
| 章节页 | `/<bookid>/<chapterid>.html`（长章另有 `-2.html` 分页） |
| TXT 索引 | `/<bookid>/txt.html` → 列出 `/txt/?id=<bookid>&p=<n>`（每 500 章一包） |
| 搜索 | `/i/so.aspx` → GET `/i/sor.aspx?key=<关键字>` |

- 无 `robots.txt`（返回 404，即站点未声明任何限制）。即便如此，本插件一律
  **串行 + 节流**（默认两次请求间隔 ≥ 2 秒并叠加随机抖动），从不并发抓取。
- TXT 端点服务端限速（实测 25~35 KB/s），单包 10MB+ 会持续数分钟；
  **不支持 Range**（无法断点续传），也不返回 `Content-Length`。
- TXT 内部格式：UTF-8 + CRLF；开头 4 行封面块（`《书名》`/`作者：`/`来源：`/`网址：`）
  加一个空行，随后是「一行章节标题 + 若干全角空格缩进的正文行」。

## 怎么加一本书

把下面这一段加进 `plugins/shudugu.org/sources.json`（数组里的一项），
改掉 `name` / `path` / `book_id` 即可。`book_id` 是书籍页 URL 里的数字，
例如 `https://www.suduguu.com/51/` → `"51"`。

```json
{
  "name": "shudugu-book",
  "description": "速读谷：某本书",
  "path": "Shudugu/某本书/",
  "parallel": false,
  "pipeline": [
    {
      "module": "shudugu.org:get-book",
      "params": {
        "book_id": "51",
        "min_interval": 2.0,
        "jitter": 0.6
      }
    },
    {
      "module": "shudugu.org:get-txt",
      "params": { "html_fallback": true }
    },
    "shudugu.org:split-txt",
    "shudugu.org:fill-chapters",
    "builtin:update-library"
  ]
}
```

配置改动会改变插件哈希 → 下次启动要求重新确认信任，属正常现象。

然后：

```bash
python main.py sources update shudugu-book
```

## 快捷加书脚本

手改 `sources.json` 容易写错，直接用脚本：

```bash
# 自动联网取书名，生成默认 name/path 并写入 sources.json（1 个请求）
python plugins/shudugu.org/add_book.py --url https://www.suduguu.com/51/

# 离线：不联网，用 book_id 当 name
python plugins/shudugu.org/add_book.py --book-id 51 --offline

# 只清某本书的本地中转缓存（不影响已入库内容），重下整本前用它
python plugins/shudugu.org/add_book.py --book-id 51 --clear-cache

# 先看将要写入的条目、不落盘
python plugins/shudugu.org/add_book.py --book-id 51 --dry-run
```

脚本只改 `sources.json`，**不碰 `src/`**；按 `book_id` 去重（同 id 追加会变覆盖）。
写入后照常 `python main.py sources update <name>`。

## 断点续传 / 缺包复用

整本 TXT 限速明显（实测 25~35 KB/s），一次全量下载要十几分钟，且站点
**不支持 Range**。因此 `get-txt` 把分包落进一个**持久缓存区**并跨多次
`sources update` 复用：

- 缓存位置是**模块级的 assets 区**，键为**书籍 id**（不是源名——同一本书
  换源名 / 被多个源引用时仍接着用同一份）：URI
  `get://assets/modules/shudugu.org:get-txt/cache/<book_id>/`（物理位置
  `<assets>/local/modules/shudugu.org/get-txt/cache/<book_id>/`）。所有读写都经
  URI 走本插件自己的 token —— 插件不写 `content/`，也不碰 assets 目录；
- 已下好的分包直接跳过，**中断或限速失败后再跑一次只会补缺包**，不重下整本；
- 该缓存区**不会被管线清理**（`get-txt` 只把硬链接后的临时目录交给下游，
  管线销毁的是临时目录，缓存毫发无损），所以断点续传对「再次
  `sources update`」同样有效；
- 失败的分包会被截断为 0 字节（不算缓存），下次自动补下；
- 想无视缓存全量重下，在 `get-txt` 的 `params` 里加 `"force": true`（脚本
  用 `--force`）；
- 清缓存用上面的 `--clear-cache`（或手动删那个目录）。

> 旧版把缓存藏在 `<content>/.cache/shudugu/<book_id>/`；该位置已废弃，
> 目录可以手动删掉（`--clear-cache` 也会顺手清理）。切换位置后第一次
> `sources update` 需要重新下载整本。

注意：缓存只加速下载，最终切章仍以书籍页目录为准（`split-txt` 校验），
缺失范围仍交给 `fill-chapters` 用单章 HTML 兜底。

## pipeline 每一步在做什么

1. `shudugu.org:get-book` — 抓书籍页：书名 / 作者 / 分类 / 状态 / 简介，
   以及**权威目录**（`<div id="list">`）；再抓 `txt.html` 得到 TXT 分包列表。
2. `shudugu.org:get-txt` — 逐个分包**流式**下载进本源 assets 缓存区
   （自带 urllib，见下），连同 `meta.json`（书籍信息 + 已下载/缺失分包范围）落盘。
   分包下载失败时：重试耗尽仍失败 → 记入「缺失范围」，交给第 4 步兜底；
   `html_fallback: false` 则直接报错中止。
3. `shudugu.org:split-txt` — 用书籍页目录驱动切分 TXT：标题行必须按目录顺序
   逐个出现，**数量和顺序都必须对得上**，任何错位即报错中止（宁可不全，不要错版）。
   缺失分包覆盖的那些章节留空 body。
4. `shudugu.org:fill-chapters` — 对留空章节回退到单章 HTML 抓取。**长章在站点上
   会被切成 `-2.html` / `-3.html` 多页**，这一步自动跟随「下一页」直到跳到下一章，
   把多页合并成一章；首页就遇到 403 / 404 等致命状态码会中止，但**跟页过程中
   某一分页页失败时只保留已抓到的页、不会把整本 999 章全废掉**（宁可这一章少几段）。
5. `builtin:update-library` — 写入 VFS。

## 为什么自带的 urllib 下载不放进 core

`src/core/http.py` 用 curl_cffi，它的 `timeout` 是**总时长**，面对限速数分钟的
整包下载必然超时；而 urllib 的 `timeout` 是**每次读**的超时，天然适配慢速流。
按约定，站点相关的一切（请求头、节流、下载）都留在这个插件里，`src/` 不动。

## 可调参数

| 参数（写在 `params` 里） | 默认 | 含义 |
| --- | --- | --- |
| `book_id` | — | 必填。书籍 id（`51`）或完整书籍页 URL |
| `base_url` | `https://www.suduguu.com` | 起点域名；其余候选与自愈见下 |
| `min_interval` | `2.0` | 同站点两次请求的最小间隔（秒） |
| `jitter` | `0.6` | 在间隔上叠加 `[0, jitter]` 的随机抖动的抖动上界（秒） |
| `read_timeout` | `30` | 单次读超时（秒）；慢速下载靠它判死连接 |
| `html_fallback` | `true` | TXT 分包失败时是否允许回退单章 HTML |
| `force` | `false` | `get-txt` 忽略缓存、强制全量重下 |
| `max_pages` | `20` | 单章 HTML 最多跟随多少页 |
| `retry` | 见模块默认 | `{"max_times": n, "delay": sec}` |

**别把 `min_interval` 调小**：429 / 403 出现时插件只会退避或中止，不会无脑重试。
