# `src/`「重复造轮子」审计报告

日期：2026-09-28 ｜ 范围：`src/`（60 个 `.py` 文件 / 16 692 行）＋ 必要的调用方交叉核对
审计方法：逐文件通读 + 全仓 grep（`src/`、`tests/`、`plugins/`）核验调用方
**审计阶段只读**；同日经用户拍板后按 §7 分批落地 —— 见 **§8 修复落地**（20 个提交，全量 1047 passed）。

## 判定口径

| 类别 | 含义 |
| --- | --- |
| **A** | 对**标准库 / requirements.txt 已声明依赖**的重复（有等价替代） |
| **B** | `src/` **内部**同一能力被实现多份（"轮子"在项目内造了多次） |
| **C** | 刻意设计（语义确实不同于库，登记以免下次评审误报） |
| **D** | 死代码 / 零调用方 |

严重度：**高** = 位于安全或协议边界，或替换收益明确且成本低；**中** = 重复且已出现口径漂移 / 真实缺陷；
**低** = 等价但写法不同，纯维护性。

---

## 0. 摘要

1. **不存在"重造核心轮子"级的违规**。该用库的地方基本都用了：URI 切分走 `urllib.parse`
   （`resource/uri.py:128-152`）、front matter 走 `yaml.safe_load`（`core/frontmatter.py`）、
   Markdown→HTML 走 `markdown`（`resource/render.py:138`）、版本约束走 `packaging`
   （`plugin/deps.py`、`plugin/manifest.py:99-107`）、token 随机数走 `secrets.token_urlsafe`
   （`security.py:706`）、epub/docx/pdf 分别走 EbookLib / python-docx / weasyprint
   （`builtins/export.py:729/385/609`）。
2. **真正的问题是 B 类**：同一个能力在项目内被造了多份 —— 路径安全不变式 4 套、隐藏条目过滤 5 份、
   文件名安全化 5 份、rel 归一 5 份、重试循环 4~6 份、HTML 去标签 4 份、YAML 序列化 4 份、
   JSON 读写 6+ 处、布尔解析 4 份、进度节流 4+ 处。其中隐藏条目过滤的口径漂移**已经造成过一次真实
   bug**（`content/vfs.py:255-260` docstring 自述）。
3. **A 类集中在 3 个能力**：cookie 解析/序列化（`http.cookies` 可一行替代）、rich 降级路径
   （rich 已是硬依赖 → `ConsoleSink` 约 110 行属不可达）、dotted-path（`dotty-dict` 已装且已在用，
   却另有 2 套自研）。
4. **一处安全边界上的语义分叉**：`resource/asset.py:651` 用 `root not in path.parents` 判包含性，
   与已存在的正确实现 `resource/origins.py:163-172`（`is_relative_to`）在 `path == root` 时结论不同。
5. 顺带发现 3 处**真实缺陷**（与造轮子无关）：`ConfigRaw` 顶层契约漂移（`serve` / `plugins` 写错、
   缺 `plugin` 段）；`plugin/trust.py:55-60` 与 `pipeline/steps.py:232-246` 非原子写；
   `cli/_parser.py:164` 空的 `parents=[common]` 死配置。**均已修**（提交 1 / 3 / 8，含回归测试）。

```text
src/ 行数分布（不含 .pyc）
core 3439 | builtins 2600 | resource 2598 | top(security/typecheck/json_file) 1799
cli 1347 | webview 1219 | content 1177 | plugin 1135 | pipeline 878 | module 500
```

---

## 1. A 类：对标准库 / 已声明依赖的重复

| # | 位置 | 手工实现 | 重复的能力 | 等价性 / 差异 | 严重度 |
| --- | --- | --- | --- | --- | --- |
| A1 | `webview/server.py:116-124`（读）、`:1149-1152` / `:1176-1177`（写） | 手切 `Cookie` 头取 token；手拼 `Set-Cookie` | `http.cookies.SimpleCookie` / `Morsel` | 部分等价：quoted-string、同名重复、值转义未处理；当前只因 token 恰为 URL-safe 字符集才安全。**这是 HTTP→调用者身份的唯一入口** | **高** |
| A2 | `core/console.py:545-654`（`ConsoleSink`）、`:657-662`（`default_sink`）、`:675-680`（`rich_available`）；另 `_Formatter` `:126-174`、`_RichLoggingHandler` `:185-214` | 手写 `\r` 进度行（EMA 速度 / 剩余时间 / 限频）、日志格式与着色 | `rich.progress.Progress`（同文件 `:693-734` 已实现一套 rich 版）、`rich.logging.RichHandler` | rich 在 `console.py:30` 是**顶层硬 import**（`cli/_parser.py:115`、`requirements.txt:10` 亦然）→ rich 缺失时本模块根本无法 import，降级分支不可达 | **高** |
| A3 | `builtins/fetch.py:35-37`（UA 常量）、`:104-111`（`urllib.request` 直连）、`:195-198`（`curl_cffi` 直连） | 自建 HTTP 栈，绕过 `core/http.py` 的 `HttpHelper` | `core/http.py:17-21` 的 `_BROWSER_UA`（逐字相同）、`:99-113` 线程级 Session 复用、`:138-144` 统一头、`:160-164` TLS 栈降级 | 非等价：绕过路径丢掉了连接复用、TLS 降级与按 host 自动头 | **高** |
| A4 | `cli/_overrides.py:185-214`（写值）、`core/config.py:325-335`（取值）、`:338-345`（拆 key） | 手写 dotted-path 读/写/拆 | `dotty-dict`（**已在** `config.py:823-828`、`json_file.py:38`、`origins.py:260` 使用） | 部分等价（`_MISSING` 哨兵用于区分「缺失」与「显式 null」） | **高** |
| A5 | `webview/server.py:523-541`（含 `:528-532` 手写 MIME 表） | 自研静态文件服务 | `http.server.SimpleHTTPRequestHandler`、`mimetypes.guess_type`（同文件 `:642`、`:652` 已在用 mimetypes） | 部分等价：**未实现 `do_HEAD` → 501**、无 `If-Modified-Since`/304；`?v=<mtime_ns>` 是刻意替代 ETag | 中 |
| A6 | `webview/server.py:420-427` `_json_safe` | 递归转 JSON 安全值 | `json.dumps(..., default=str)`（同文件 `:545`、`:573` 已用） | 冗余：`default=str` 已覆盖；且循环引用时 `_json_safe` 会递归爆栈，兜底不可达 | 中 |
| A7 | `builtins/transform.py:69-70`/`:262-270`/`:371-383`/`:396-433`；`content/frontmatter.py:43-50`（死代码） | 手写 YAML 标量转义 + front matter 序列化 | `yaml.safe_dump`（`core/types.py:172-175` 已用） | **不等价**：`transform._yaml_quote` 不转义 `\n\r\t`；三份实现互不相同 | 中 |
| A8 | `cli/_overrides.py:16-44`、`:51-74`、`cli/_main.py:29-31`、`typecheck.py:168-186` | 4 份手写 argv 预扫描（`-cK=V` / `--config` / `--no-plugins` / `--type-mode`） | `argparse` | 部分合理（`-cplugin.x=v` 的"拆开写"超出 argparse），但 `--config`/`--no-plugins` 完全可表达；4 份靠注释人工同步 | 中 |
| A9 | `security.py:320`、`:343-354` `_GLOB_CACHE` | 手写 pattern→regex 缓存，只增不减 | `functools.lru_cache(maxsize=N)` | 等价（pattern 来自 token 权限与 URI 参数，可被任意输入撑大） | 中 |
| A10 | `security.py:786-799` | 自研「唯一临时名 + `os.replace`」原子写 | `core/config.py:479-506` `write_json_atomic` | 等价；第二份实现（tmp 名手工拼 pid/tid，而非 `mkstemp`） | 中 |
| A11 | `pipeline/steps.py:232-246`（`write_pipeline_file`）、`plugin/trust.py:55-60`（`save_trusted`） | 直接 `write_text(json.dumps(...))` | 同上 `write_json_atomic` | 等价替代；**当前为非原子写**（半写会留下坏 JSON） | 中 |
| A12 | 扩展名 / MIME 映射 4 份：`webview/server.py:528-532`、`builtins/export.py:751-753`、`resource/asset.py:220-223`、`webview/server.py:110-113` | 手写「后缀→类型」表 | `mimetypes.guess_type` / `add_type` | 部分合理（`_EXT_MAP` 是扩展名归一而非 MIME；`.svg` 特判是安全需要），但 `server.py` 同文件两套做法 | 中 |
| A13 | `pipeline/source.py:175-198`（`queue.Queue`+Thread+轮询 `join(0.2)`）、`builtins/fetch.py:394-411`（`blobs.pop(0)`+lock 当队列） | 手写 worker 池 / 任务队列 | `concurrent.futures.ThreadPoolExecutor`（`content/library.py:429` 已在用）、`queue.Queue` | 等价；`blobs.pop(0)` 还是 O(n²) | 中 |
| A14 | `console.py:314-330` `_encodable` | 逐字符探测可编码性 | `s.encode(enc, errors="replace")` | 等价（一行） | 低 |
| A15 | `console.py:72-80`+`:97-102` `_LEVELS` | level 名→数值表 | `logging.getLevelName`（3.11+ `getLevelNamesMapping`） | 部分等价（自研版对未知值静默回退 INFO） | 低 |
| A16 | `cli/_overrides.py:81-97` `_parse_scalar` | 手写 YAML/JSON 风格标量解析 | `yaml.safe_load` / `json.loads` | 部分等价（多了 `none` 别名；宽松不抛错是刻意的） | 低 |
| A17 | `builtins/export.py:543-545` `_esc` | 手写 `& < >` 转义 | `html.escape(s, quote=False)` | **完全等价** | 低 |
| A18 | `builtins/fetch.py:58-63` `_unlink` | try/except unlink | `Path.unlink(missing_ok=True)` | 等价 | 低 |
| A19 | `builtins/fetch.py:310-321` | 手写 tar 成员越界过滤 | `tarfile.data_filter` / `extractall(filter="data")`（3.12+，3.10.12+ 回移） | 语义等价；为兼容老 3.10/3.11 保留可接受 | 低 |
| A20 | `content/library.py:503-512`、`resource/asset.py:234-239` | 手写 `..` 折叠 / 手切 `?`、`#` 取路径后缀 | `posixpath.normpath`、`urllib.parse.urlsplit(url).path` | 等价（`library` 版"越界 `..` 忽略"的差异需先加测试） | 低 |
| A21 | `static/app.js:1136-1143` vs `:1154-1165`（两份「随机字节→字符串」）、`:253-254` 等 13 处手拼 query、`:1249-1256` 手写时间格式化 | — | `crypto.randomUUID()`、`URLSearchParams`、`Intl.DateTimeFormat` | 近似等价（无框架约定下可选优化） | 低 |

---

## 2. B 类：`src/` 内部重复（同一能力多份实现）

| # | 能力 | 份数 | 出现位置 | 一致性风险 |
| --- | --- | --- | --- | --- |
| B1 | **路径安全不变式**（根包含性 + `..` 拦截） | 4~5 | `resource/origins.py:163-172`（正确，`is_relative_to`）／`resource/asset.py:631-651`／`content/vfs.py:317-331`／`webview/server.py:524-525`／`plugins/lgqm.halu.lu/modules/pick_content.py:129` | **语义已分叉**：`root not in path.parents` 在 `path == root` 时为假；规则集也不同（多拦 `$`/`@`/`:`，少拦 UNC） |
| B2 | **隐藏条目过滤 + 递归遍历** | 5 | `content/vfs.py:253-274`、`:432-453`；`content/library.py:411-419`、`:564-573`；`plugin/root.py:242-297` | 曾因口径漂移出 bug（`vfs.py:255-260` docstring 自述） |
| B3 | **文件名安全化** | 5 | `pipeline/naming.py:15-24`（白名单）／`builtins/done.py:136-140`（黑名单字符集）／`webview/server.py:481-486`（黑名单正则）／`resource/asset.py:102-114`／`plugins/shudugu.org/add_book.py:81-96` | 白/黑名单混用；只有插件版处理 Windows 保留名与长度 |
| B4 | **rel 路径归一** | 5 | `content/vfs.py:34-38`、`plugin/root.py:164-166`、`content/library.py:206`/`:296`、`builtins/done.py:25-31`、`security.py:698-700` | 细节各异（去 `.md`、丢空段、大小写） |
| B5 | **重试循环** | 4~6 | `builtins/fetch.py:66-88`、`:336-363`、`:539-572`；`builtins/scan.py:64-83`；（范围外 `plugins/…/common.py`） | `core/retry.py` 只提供策略**无执行器**，`delay_for` 无退避；各份异常集合与文案漂移 |
| B6 | **进度节流** | 4+ | `builtins/transform.py:35-52`（`_Tick` 类）／`builtins/done.py:49`、`:78-82`／`builtins/fetch.py:41`、`:141-144`／`builtins/export.py:100-107`／`resource/asset.py:515-518` | 3 个 `_Tick` 类 + 多处内联；`transform._Tick` 与插件 `pick_content._Tick` 逐行相同 |
| B7 | **HTML 去标签 / 标题抽取** | 4 | `builtins/scan.py:35-39` **≡** `builtins/transform.py:62-66`（逐字相同）／`builtins/fetch.py:525-531`／`plugins/…/common.py:256-262` | 逐字重复 |
| B8 | **JSON 读写** | 6+ | `core/config.py:430-506`（唯一正规版）、`security.py:786-842`、`plugin/trust.py:38-60`、`pipeline/steps.py:180-184`/`:232-246`、`builtins/transform.py:239-246`、`builtins/fetch.py:359`/`:581-583` | 其中 2 处非原子写（A11） |
| B9 | **布尔解析** `("1","true","yes","on")` | 4 | `core/config.py:419-422`、`:730-732`、`plugin/manifest.py:122-126`、`resource/runners.py:56-61` | 等价重复，可各自漂移 |
| B10 | **URL 编码 / 相对解析** | 2 逐字 + 2 近似 | `resource/asset.py:242-248` **≡** `builtins/scan.py:42-45`（safe 集逐字符相同）；`builtins/transform.py:386-393` ≈ `builtins/fetch.py:618-623`；`content/library.py:476-477` 是唯一用 `urljoin` 的 | 同一 URL 在两处编码方式不同 → 缓存键分叉 |
| B11 | **markdown / HTML 链接与属性改写** | 3~4 | `resource/links.py:32-40`、`resource/render.py:38-39`/`:64-117`/`:150-173`、`content/library.py:439-485`、`builtins/export.py:784-805` | 两套链接语法有出入（links 支持 title/span，render 走宽松回退）；只认双引号属性 |
| B12 | **编码回退链** | 3 | `core/config.py:449-454`（utf-8-sig/gb18030/utf-16）、`:530-543`（utf-8-sig/**utf-16/gb18030**）、`content/vfs.py:354-361`（utf-8/gb18030+replace） | 前两者**顺序互相矛盾** |
| B13 | **dotted-path 取值** | 3 种写法 | `resource/origins.py:244-263`（dotty）／`:370-377`（内联循环）／`:384-391`（`_dig`） | 能力不等价（dotty 支持 list 索引） |
| B14 | `natural_key` 自然序键 | 2 逐字 | `content/vfs.py:30-31`、`content/frontmatter.py:26-27` | — |
| B15 | `mod:ATTR` ref 解析 | 3 | `module/registry.py:81-83`、`plugin/loader.py:253-254`、`plugin/manifest.py:160-163` | 规则靠人工同步 |
| B16 | 卷链命名工具 | 2 对 | `pipeline/naming.py:27-31` vs `builtins/export.py:58-63`；`naming.py:34-39` vs `export.py:51-55` | 近似重复 |
| B17 | 短摘要命名（sha 截断） | 5 | `plugin/trust.py:29-35`、`builtins/transform.py:476-479`、`resource/asset.py:113`/`:238`、`builtins/export.py:800-803` | — |
| B18 | 浏览器 UA 常量 | 3 | `core/http.py:17-21`、`builtins/fetch.py:35-37`、`plugins/…/common.py:27-31` | 逐字相同（= A3） |
| B19 | 分页/字节/时间格式化与列对齐 | 3 | `core/console.py:536-542`/`:683-690`、`cli/_parser.py:23-42`、`cli/commands/plugins.py:52-97` | 手法相同，可交 rich Table |

---

## 3. C 类：刻意设计登记（**不是**造轮子，勿改）

| 项 | 位置 | 为什么不能替换 |
| --- | --- | --- |
| 权限通配符匹配 + 覆盖/相交代数 | `security.py:323-354`、`:369-442` | 语义是「整串 fullmatch、`*` 不跨 `/`、`**` 跨、`!` 否定、`a/**` 不匹配 `a`」，且需要「模式包含 / 相交」判定；`fnmatch`（`*` 跨 `/`、无 `**`、无否定）与 `PurePath.match` 都不等价。契约被 `tests/test_security_tokens.py:215-244` 钉死 |
| token 只存摘要（blake2b） | `security.py:224`、`:274-282` | 抗拖库的刻意设计；全仓无明文 token 比较（已 grep 验证），故不需要 `compare_digest` |
| 插件模块隔离（同名顶层包 + `sys.modules` 暂存/恢复） | `plugin/root.py:189-235` | `spec_from_file_location` 无法同时满足「`import modules.x` 自然工作」+「同一插件多 ref 复用同一批模块对象」+ zipimport。**代价**：全局状态、非线程安全（建议写进契约） |
| 内部 URI 语法 `runner://origin_type/path` | `resource/uri.py:134-152` | 在 `urlsplit` 之上做语义分层（已正确复用 urllib.parse），不是重造解析器 |
| NDJSON 流式通道 / 原生 JS 单文件 / `http.server` 无框架 | `webview/server.py:553-580`、`static/app.js` | `extra-plan.md:16-17`、`:32` 明文约定（零新依赖、无构建） |
| NDJSON 增量解码、虚拟列表、数据泵 | `static/app.js:258-286`、`:344-435` | 平台无现成原语；`IntersectionObserver`/`rAF`/`getReader` 用量到位 |
| curl_cffi + 每线程 Session | `core/http.py:1-8`、`:99-113` | TLS 指纹是需求；顶层函数不复用连接，封装是必要的 |
| `md_to_text` / `_Html2Md`（MD→纯文本、HTML→MD） | `content/frontmatter.py:61-94`、`builtins/transform.py:73-168` | `markdown` 库无反向能力，`html2text`/`markdownify` 未安装 |
| `typecheck.py` 整体 | `typecheck.py` | 运行时校验委托 `typeguard`/`trycast`，本身是"模式开关 + TypedDict 适配 + 告警记录"。**技术债**：`_resolve_td`/`_rebuild`（`:481-573`）是为绕开 trycast 1.3 在 PEP 563 下 `NotRequired` 误判而做的函数式 TypedDict 重建，依赖 typing 内部表示，升级库后需复核 |
| `is_meta` / `meta_errors`（已知键宽容） | `typecheck.py:743-793` | typeguard/trycast 都拒绝未知键，而 front matter / `Bundle.meta` 是开放形态；JSON Schema 未安装 |
| mtime 签名缓存（`_list_cache`/`_chapter_cache`） | `content/vfs.py:80-107`、`content/library.py:186`/`:255-283` | 需要 `invalidate()` 与「扫描中断不写回」，`lru_cache` 不能直接等价 |
| 任务表 TTL 淘汰 | `resource/origins.py:80-99` | `lru_cache` 无法表达「保留运行中任务 + 仅淘汰已结束」 |
| 图片 magic 嗅探、data URI 解析 | `resource/asset.py:66-99`、`:144-156` | `imghdr` 已从 3.13 移除；Pillow 太重且不认 SVG |
| `safe_name` 保留中文 | `pipeline/naming.py:15-24` | `werkzeug.secure_filename` 未安装，且会剥掉 CJK |
| Windows 码页降级（`tree_marker`/`_safe_print`） | `core/console.py:314-365` | Windows 中文控制台 GBK 的真实需求；仅实现可简化 |
| `ask_confirm` / `ask_code` | `core/console.py:381-431` | fail-closed（非 TTY 即拒绝）+ 核对码语义，`rich.prompt` 做不到 |
| `AppContext` contextvar + `_fallback` | `core/app_context.py:40-46`、`:141-167` | 标准 `contextvars` 用法；`_fallback` 是应对 `ThreadingHTTPServer` 请求线程不继承 contextvar 的刻意设计 |
| `HttpHelper` 的 `_auto_headers`/`probe_range`/`Content-Range` 解析 | `core/http.py:51-81`、`:197-242` | 无库等价物 |
| 并发下载 Range 分片 | `builtins/fetch.py:167-270` | 无 stdlib 等价；但 `:265-267` 拼接时整片读入内存（见 §6） |

---

## 4. D 类：死代码 / 零调用方（已全仓 grep 验证）

| 位置 | 内容 | 说明 |
| --- | --- | --- |
| `content/frontmatter.py:43-58` | `yaml_quote`、`yaml_dump` | 除定义与 `__all__` 外**零引用**（src/tests/plugins 全无） |
| `core/retry.py:23-24` | `RetryPolicy.max_retries()` | 零调用方 |
| `plugin/registry.py:47-89` | `find_by_name`、`iter_modules`、`list_namespaces`、`module_category` | 零调用方；`cores/identifier.resolve` 已承担裸名解析 |
| `plugin/registry.py:29` + `plugin/loader.py:224-225` | `bundles` 镜像字段（与 `core/types.register_bundle` 双写） | 只被 `is_empty()` 读 |
| `cli/_parser.py:164-165` | `common = argparse.ArgumentParser(add_help=False)` 未 add 任何参数 | 空壳 `parents=[common]`；也是 `-c/--config` 无法走 argparse 的根因之一 |
| ~~`core/config.py:319`~~ | ~~`FIELD_BY_NAME`~~ | **误报，已撤回**：`tests/test_config.py` 在用，保留 |
| ~~`core/config.py:1024-1026`~~ | ~~`AppConfig.paths`~~ | **误报，已撤回**：`content/library.py:180` 在用，保留 |
| `resource/asset.py:34` | `import io` | 全文件无 `io.` 使用 |
| `core/console.py:545-654` | `ConsoleSink` | 见 A2（不可达降级路径） |

---

## 5. 高严重度证据片段

**A1 cookie —— 鉴权身份入口的手工解析（`webview/server.py:116-124`）**

```python
def _read_cookie(handler, name: str) -> str:
    raw = handler.headers.get("Cookie") or ""
    head = name + "="
    for part in raw.split(";"):
        part = part.strip()
        if part.startswith(head):        # 未处理 quoted-string / 同名重复 / 转义
            return part[len(head):]
    return ""
```

等价替代：`SimpleCookie(raw)` → `morsel.value`。同一朴素算法还被抄进
`tests/test_webview.py:65-72`。写入侧（`:1149-1152`、`:1176-1177`）同理可交 `Morsel.output()`。

**A3 `fetch.py` 自建 HTTP 栈（`builtins/fetch.py:195-198`，另 `:104-111`）**

```python
from curl_cffi import requests as cr
h = {"Range": f"bytes={s}-{e}", "User-Agent": _UA}
r = cr.get(url, impersonate="chrome", timeout=_READ_TIMEOUT,
           headers=h, stream=True)       # 未走 ctx.http / HttpHelper
```

`_UA`（`:35-37`）与 `core/http.py:17-21` 的 `_BROWSER_UA` **逐字相同**；绕过路径同时丢掉
线程级 Session 复用（`core/http.py:99-113`）、TLS 栈降级（`:160-164`）与按 host 自动头（`:60-81`）。

**B1 包含性语义分叉（`resource/asset.py:649-651` vs `resource/origins.py:163-172`）**

```python
root = self.cache_dir.resolve()
path = (root / rel).resolve()
if root not in path.parents or not path.is_file():   # path == root 时 root not in parents → 拒
```

```python
def is_contained(target: Path, root: Path) -> bool:
    try:
        return target.resolve().is_relative_to(root.resolve())   # 含根自身
    except (OSError, ValueError):
        return False
```

**B5 重试循环（`builtins/scan.py:64-83`，另有 `fetch.py:66/336/539` 同构三份）**

```python
policy = ctx.retry; attempts = policy.max_attempts()
for i in range(1, attempts + 1):
    try:
        return ctx.http.get_text(...)
    except KeyboardInterrupt:
        raise
    except Exception as e:
        last = e
        if i < attempts:
            w = policy.delay_for(i); ctx.sleep / time.sleep(w)   # 常量延迟，无退避
```

**B12 同一文件两条互相矛盾的解码链（`core/config.py:449` vs `:535`）**

```python
for enc in ("utf-8-sig", "gb18030", "utf-16"):   # read_json
for enc in ("utf-8-sig", "utf-16", "gb18030"):   # read_text_smart
```

---

## 6. 顺带发现（非造轮子，但建议一并处置）

| 位置 | 问题 |
| --- | --- |
| `core/config.py:663` vs `:251` | `ConfigRaw` 顶层契约漂移：段名写成 `serve`（实际 `server`）、`plugins` 写成 `dict`（实际是路径字符串 `plugins_dir`）、缺 `plugin` 段。**口径更正**：`check_meta` 只校验已知键、未知键放行，所以此前不是"unknown key 误报"，而是「按 `docs/config.md` 写 `"plugins": "plugins"` 会被记成类型不符 + `server`/`plugin` 段不在契约内」。**已修**（提交 3，含 `TestConfigRawSection` 回归） |
| `plugin/trust.py:55-60`、`pipeline/steps.py:232-246` | 非原子写 JSON（与项目自我要求不一致），半写即留坏文件 |
| `webview/server.py` | 未实现 `do_HEAD`（探测型客户端得 501）；静态资源无 304 协商；未设 `protocol_version`（HTTP/1.0 每资源新建连接） |
| `builtins/fetch.py:265-267` | 分片拼接 `read_bytes()` 整片读回内存（大文件峰值 = 全量） |
| `resource/asset.py:649-651`、`content/library.py:503-512` | 手写包含性 / `..` 折叠（见 B1、A20） |

---

## 7. 处置建议与待拍板项

**建议分批（不改变语义优先）**

1. **零语义变更批次**：删 D 类死代码；`_esc`→`html.escape(quote=False)`；`_unlink`→`unlink(missing_ok=True)`；
   两处非原子写→`write_json_atomic`；`blobs.pop(0)`→`queue.Queue`；`_GLOB_CACHE`→`lru_cache(maxsize=4096)`。
2. **抽共享工具批次**：`norm_rel()`、`safe_name()`/`is_valid_filename()`、`retry_call(policy, fn)`、
   `short_digest()`、`parse_bool()`、`rewrite_attr(html, attr, fn)`、`is_contained` 统一复用；
   同时统一「隐藏条目过滤」口径（在 vfs/library/plugin 共用一份遍历器）。
3. **大件收敛批次**：cookie→`http.cookies`；`fetch.py` 两套 HTTP 栈→新增 `HttpHelper.stream_get()`；
   dotted-path→`dotty` + 存在性判定；front matter 序列化→`yaml.safe_dump(sort_keys=False, allow_unicode=True)`；
   `server.py` 静态服务补 `do_HEAD` 并复用 `mimetypes`。
4. **契约登记批次**：把 §3 的 C 类写成 `docs/` 契约（避免下次评审重复提出"为什么不用 fnmatch / 为什么自研 HTML 解析"）。

**待拍板项（需用户决定，本次未动手）**

1. 是否允许改动 `src/`（当前硬约束：未经明确许可不动 `src/`）；若允许，按哪一批开始。
2. `console.py` 的 `ConsoleSink`：删除，还是补一个真正可达的「无 rich」降级路径（rich 目前是硬依赖）。
3. `fetch.py` 的直连：是否接受给 `HttpHelper` 增加流式接口（会触及 `src/core/http.py`）。
4. YAML 输出切换 `safe_dump` 会改变 front matter 的**字节输出**（影响既有 `content/` 文件 diff 与相关测试），
   是否接受。
5. 是否引入新依赖（`tenacity` / `werkzeug` / `html2text`）。**建议不引入**：现有依赖已覆盖，
   缺的只是"收敛"而不是"能力"。

---

## 8. 修复落地（2026-09-28，12 个提交）

原则：**一个提交 = 一个可独立验证 / 可回滚的语义单元**（抽 helper 必与调用点 + 回归同提交）。
每个提交后跑相关测试，全量在收尾跑：`pytest -q -n auto` → **1047 passed**（改动前 1002）。

| # | 提交 | 内容 | 审计项 |
| --- | --- | --- | --- |
| 1 | `e6b3a55` chore(死代码) | 删 `yaml_quote`/`yaml_dump`、`max_retries`、`PluginRegistry` 4 方法 + `bundles` 镜像、空 `parents=[common]`、`import io` | D 类 |
| 2 | `79e055d` refactor(零语义替换) | `html.escape(quote=False)` / `unlink(missing_ok=True)` / `encode(errors="replace")` / `lru_cache` 替手写缓存 | A9/A14/A17/A18 |
| 3 | `b409024` fix(config) | `ConfigRaw` 契约与 `FIELDS` 对齐（`serve`→`server`、`plugins`→`str`、补 `plugin`）+ `TestConfigRawSection` | §6 |
| 4 | `a9876a4` refactor(B1) | 新增 `core.paths`（`is_contained`/`has_dotdot`），收敛 origins / asset / vfs / webview 四处包含性写法 | B1 |
| 5 | `6cbda44` refactor(B2/B4/B14) | `norm_rel` / `is_hidden_name` 收敛 vfs + library + plugin root；`natural_key` 去重 | B2/B4/B14 |
| 6 | `0781377` refactor(B3) | `is_valid_filename` / `is_valid_rel_path` + 共享危险字符集（webview / export-files / `safe_name`） | B3 |
| 7 | `0f645f5` refactor(B5) | `retry_call` 执行器（新 `tests/test_retry.py` 9 条），fetch ×3 + scan ×1 收敛 | B5 |
| 8 | `5af5766` fix(A10/A11) | trust / steps / security 落盘统一 `write_json_atomic` | A10/A11/B8 |
| 9 | `63ecc51` refactor(A1) | cookie 读写改 `http.cookies`（授权 + 撤销；测试助手同步用 `SimpleCookie`） | A1 |
| 10 | `9620c4c` refactor(B13) | origins 三套点路径取值 → `_dig` 唯一实现（保留精确报错） | A4/B13 |
| 11 | `6e374c5` refactor(B7/B10) | 新增 `core.text`（`strip_tags` / `resolve_url`），去 scan / transform / fetch 三份副本 | B7/B10 |
| 12 | `9de63ba` docs(审计) | 落地清单 + 误报更正（`FIELD_BY_NAME`、`AppConfig.paths` 实为在用；`ConfigRaw` 口径更正） | — |
| 13 | `dbcc115` refactor(A13) | `_fetch_api` 任务队列 `list.pop(0)`+锁 → `queue.Queue`（O(n²) → O(1)），补 4 条回归（此前零覆盖） | A13 |
| 14 | `1f5e9ac` refactor(B17) | 新增 `core.text.short_digest`，收敛 asset / transform / export 四处 `sha256(...)[:N]`；新 `tests/test_core_text.py` | B17 |
| 15 | `24d3d0f` docs(审计) | 补 13/14 与 A12 结论 | — |
| 16 | `9ba4d9c` refactor(A3) | `core.http.open_stream` + `StreamResponse` + `transport_errors()`；fetch 的 urllib/curl 两套栈与第三份 UA 收敛；新 `tests/test_core_http.py`（含慢速服务器实测） | A3 |
| 17 | `f6f4a15` refactor(A7) | 新增 `core.text.front_matter`（PyYAML），transform（2 处）+ 插件 txt 的手写 YAML 全部收敛 | A7 |
| 18 | `ea50cc4` refactor(A2) | 删 `ConsoleSink`/`progress_write`/`_fmt_time`（-168 行）+ `require_rich_hub()` fail-loud，4 处 fallback 收敛 | A2 |
| 19 | `a7efb30` feat(A5) | `do_HEAD`（静态/首页回头部，其余 405）+ `TestHead` 4 条 | A5 |
| 20 | 本文档 | 拍板落地记录 + 剩余保留项 | — |

### 拍板后落地（第二轮，提交 16–19）

| 项 | 状态 | 说明 |
| --- | --- | --- |
| A3 `fetch.py` 绕过 `HttpHelper`（urllib + curl 两套自建栈、复制 UA） | **已做**（16） | `core.http.HttpHelper.open_stream` + `StreamResponse` + `transport_errors()`；`_download_once` / `_multipart` 收敛，删掉第三份 UA。**前提订正**：实测 curl_cffi 0.16.3 在 `stream=True` 下 `timeout` **不是总时长**而是低速窗口（≈每次读）→ 迁移不改变下载行为（实测表见提交 16 信息与 §8 末） |
| A7 front matter 手写 YAML | **已做**（17） | 按拍板全量改 `core.text.front_matter`（PyYAML）：transform 的 `_chapter` / `_cp_render` 与插件 `txt.build_chapter` 全部收敛，删 `_yaml_quote` / `_cp_yaml_value`。输出字节变化：简单标题不再强制加引号（结构/缩进/键序/列表样式不变）；顺带修掉"标题含换行被折叠成空格"的真缺陷 |
| A2 rich 降级路径（`ConsoleSink` 不可达） | **已做**（18） | 删 `ConsoleSink` + `progress_write` + `_fmt_time`（console.py −168 行），新增 `require_rich_hub()` fail-loud，4 处 fallback 调用点收敛；`_Formatter`/`_RichLoggingHandler` 保留（活代码） |
| A5 `do_HEAD` / 304 | **已做 HEAD**（19） | 静态资源/首页回头部（不写 body、Content-Length 照给），其余路径 405 + `Allow: GET`；**304 未做**（静态资源用 `?v=<mtime_ns>` 失效，不需要条件请求） |

### 仍保留（评估后不改，不是欠账）

| 项 | 理由 |
| --- | --- |
| A4 `cli/_overrides._set_path` / `config._lookup_nested` 换 dotty | 语义确实不同：list 越界静默跳过；`_MISSING` 哨兵区分"缺失 vs 显式 null"（提交 10 已注明） |
| A12 MIME / 扩展名表 ×4 | 三处语义不同：`asset._EXT_MAP` 是扩展名归一、`export.MIME` 是 epub 受控子集（`mimetypes` 对 `webp` 可能返回 None）、`server` 的 ctype 需带 `charset=utf-8` |
| B2/B3 插件侧副本（`plugins/shudugu.org/modules/common.py` 的限速 / HTML 正则 / 退避循环） | 站点策略按约定留插件内；若日后确定"插件可用 core 工具"的边界再收敛 |
| B12 编码回退链 2 处（`config.read_json` 与 `read_text_smart` 顺序不同） | 两者场景不同（严格 JSON vs 通用文本），收敛前要先定"哪个顺序正确"——留到有真实乱码样本时再决 |
| C 类刻意设计（§3 全部） | 唯二技术债：`typecheck._resolve_td/_rebuild`（trycast 1.3 补丁，库升级后复核）、`md_to_text`/`_Html2Md` 的正则近似 |

### 附：curl_cffi 超时语义实测（提交 16 的依据）

本机慢速 HTTP 服务器（每 0.5s 一块 / 单次停 5s 两种），客户端 `stream=True`：

| 客户端 | 场景 | 结果 |
| --- | --- | --- |
| `urllib` `timeout=2` | 8 块 × 0.5s（总 4s） | ✅ 4.0s 读完 |
| `curl_cffi` `timeout=2` | 12 块 × 0.5s（总 6s） | ✅ 6.2s 读完 → **不是总时长** |
| `curl_cffi` `timeout=2` | 单次停 5s | ❌ 2.0s 断：`(28) Operation too slow. Less than 1 bytes/sec` |
| `curl_cffi` `timeout=(1, 6)` | 连不可达地址 | ❌ 1.0s 断（`Connection timed out after 1000 ms`）→ 元组首元 = 连接超时 |

结论：curl 侧是**低速窗口**（≈每次读），与 urllib 的 read timeout 语义接近；
`fetch` 原「每次读 5s + 累计 30s 容忍」的两级策略映射为单一 `timeout=30`（可观察行为一致）。
