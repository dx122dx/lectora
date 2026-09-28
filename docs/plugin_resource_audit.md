# 插件资源管理审计与沙箱可行性评估

日期：2026-09-28 ｜ 范围：`plugins/shudugu.org`（速读谷）＋ `src/` 侧相关机制
状态：任务一（缓存改走 URI）已落地；任务二 / 三 / 四 为评估结论。

> **2026-09-28 更新**：本审计的待办项（除沙箱本身）已全部落地，§0 / §2 / §3 / §4
> 的"现状描述"部分已过时 —— 最新落地清单见文末 **§5 修复落地**（隐藏条目口径统一、
> ctx 收窄为 `PluginContext`、模块隔离单例、临时目录清理、缓存凭据、流式切分等，
> 全量 `pytest -q -n auto` 1002 passed）。**沙箱（§4.2 的 L1/L2/L3）未启动。**

---

## 0. 摘要

- 速读谷插件旧实现把 40MB+ 中转缓存直写 `content/.cache/shudugu/<book_id>/`：
  它既不在 URI / token 鉴权之内，又依赖「VFS 跳过 `.` 前缀」这条未写进契约的隐藏语义。
- 本次已把缓存迁到**本源私有 assets 区**：
  `get|open://assets/sources/shudugu.org:<源名>/cache/`（物理
  `<assets>/local/sources/shudugu.org/<源名>/cache/`），并删除了
  `cache_dir`（任意绝对路径）这个逃生口；失败 / Ctrl-C 的半成品一律截断。
- `.cache` 不显示在阅读器里，是 **VFS 的隐藏条目规则**（跳过 `.` 前缀），不是 bug；
  但该规则**只对"列出"生效**：`VFS.count`（`os.walk`）和 `Library.collect`（`rglob`）
  都不跳隐藏目录 —— 口径不一致，见 §2。
- 插件「只用 URI」目前是**约定而非强制**：`ModuleContext` 仍把 `vfs`（含根 `Path`）、
  `lock_dir`、`out_dir`、`http` 直接交给插件，进程本身还给了 `open`/`socket`/`subprocess`。
  沙箱要解决的是「把约定变成边界」，见 §4 的分阶段方案。

---

## 1. 任务一回顾：缓存迁移（已完成）

### 1.1 改动

| 文件 | 改动 |
| --- | --- |
| `plugins/shudugu.org/modules/txt.py` | 缓存前缀改为 `cache_prefix(ctx)`；探测走 `get://`、写入走 `open://…?mode=wb`、meta 经 URI 落盘；失败 / 中断截断为 0 字节；`GET_TXT.manifest.uri_permissions` 声明本源 assets 读写 |
| `plugins/shudugu.org/modules/common.py` | `stream_to_file` 的 `dest` 支持「已打开的可写流」（URI 句柄）；每次尝试前清空目标 |
| `plugins/shudugu.org/add_book.py` | `--clear-cache` 指向新位置，并顺带清理旧版 `content/.cache/…`；新增 `cache_dir()` / `source_name()` |
| `plugins/shudugu.org/README.md` | 缓存位置、参数表、迁移说明 |
| `tests/test_shudugu.py` | 新增 5 条：失败半成品不复用、Ctrl-C 截断、无 token fail-closed、清旧版遗留缓存、流式写入句柄 |

### 1.2 URI 形态与鉴权（已离线验收）

- 源名 = `sources.json` 的 `name`（默认 `shudugu-<book_id>`）；`cmd_update` 传给
  `update_sources` 的是**限定名** `shudugu.org:shudugu-605`
  （`src/cli/commands/update.py:109-119`），`_split_qualified` 拆出
  `ns="shudugu.org" / name="shudugu-605"`（`src/pipeline/source.py:41-57`）。
- 每源 token 的授权模式（`src/pipeline/source.py:99-106`）本就包含
  `open://assets/sources/{ns}:{name}/**` 与 `get://assets/**` —— 新缓存位置**无需放宽任何权限**。
- 形态说明：`assets/<首段>` 决定 category（`src/resource/origins.py:266-304`）。
  `shudugu.org:shudugu-605` 是 **identifier**，只有 `sources/` 这一 category 接受
  `ns:name` 并把它展开成 `local/sources/shudugu.org/shudugu-605/`。写成字面
  `open://assets/shudugu.org:shudugu-605/…` 会落到 `raw` category —— 物理上是不合法的
  **含冒号目录名**（Windows 无法创建），且每源 token 不覆盖。所以有效形态为
  `open://assets/sources/shudugu.org:<源名>/cache/`。
- 离线验收（真实 registry + security + AppContext，未联网）：

```
split_qualified: ('shudugu.org', 'shudugu-605')
写: open | -
读: open | <tmp>/assets/local/sources/shudugu.org/shudugu-605/cache/part-0001.txt
物理路径: <tmp>/assets/local/sources/shudugu.org/shudugu-605/cache/part-0001.txt
内容: b'hello-uri-cache'
共享 cache 区: open
越权（别的源）: error | unauthorized 未授权：open://assets/sources/shudugu.org:shudugu-497/cache/x.txt?mode=wb
未命中: error | not_found 文件不存在：nope.txt
```

（越权示例：同一 token 写别的源被拒 —— 这正是旧实现在 content/ 里拿不到的东西。）

### 1.3 遗留

- `content/.cache/shudugu/{397,497,605}`（合计 **42.6MB**）仍在仓库里，**未删除**（删除属破坏性操作，等拍板）。
  `python plugins/shudugu.org/add_book.py --book-id <id> --clear-cache` 会一并清掉。
- 迁移后第一次 `update` 需按新位置重新下载整本（旧缓存不会被自动搬运）。
- 测试：`tests/test_shudugu.py` 77 passed；全量 `pytest -q -n auto` **929 passed**。

---

## 2. 任务二：`.cache` 为什么不在阅读器里列出

### 2.1 机制

`VFS._candidates`（`src/content/vfs.py:422-443`）是 `list` / `iter_scan` / `count_children`
的**唯一**目录项来源，第一行就是：

```python
for p in items:
    if p.name.startswith(".") or p.name == "_index.md":
        continue
```

`Library._ensure_title_index`（`src/content/library.py:411-419`）同样跳过 `.` 开头的
目录与文件 —— 所以**目录树、目录页、搜索**三处都看不到 `.cache`。
这是既定的"隐藏条目"语义，**不是加载/权限问题**，也不是缓存被忽略：
缓存本身照常工作（旧实现断点续传就靠它）。

### 2.2 但"隐藏"只对列出生效（口径不一致，取证如下）

```
VFS.list('')       : ['Shudugu']          # 隐藏
VFS.count('')      : 卷/章 = (5, 2)        # 不隐藏：.cache 及其子目录算卷，.md 算章节
count_children('') : 1
rglob('*.md')      : ['.cache\\shudugu\\605\\stray.md', 'Shudugu\\605\\0001.md', ...]
os.walk dirnames   : [('.', ['.cache', 'Shudugu']), ('.cache', ['shudugu']), ...]
```

- `VFS.count`（`src/content/vfs.py:253-264`，`os.walk`）把隐藏目录计为**卷**、
  把其中 `.md` 计为**章节**；CLI 的「X 目录、Y 篇章节」用的就是它。
- `Library.collect`（`src/content/library.py:551-580`，`rglob("*.md")`）也不跳隐藏目录
  —— **导出 / 整库统计会把隐藏目录里的 md 算进去**，而 UI 里看不见它。

今天 `.cache` 只装 `.txt` / `.json`，所以实际后果只有：目录计数偏大、磁盘被占、
备份/同步会把缓存一起带走。但一旦隐藏目录里出现 `.md`，就会出现
**"阅读器看不见、导出/统计却包含"** 的一致性缺口 —— 这是比缓存本身更值得修的点。

### 2.3 结论与建议（需拍板）

1. 统一"隐藏条目"口径：让 `count` / `collect` 与 `list` 一致（或反过来显式声明
   隐藏目录参与统计）。**建议向 `src/` 提一个小 PR**：`VFS.count` 用
   `_candidates` 递归、`collect` 过滤 `startswith(".")` 的路径段。
2. 把"`.` 前缀 = 保留（不展示、不导出、不计入）"写进 `docs/`（目前只是代码事实）。
3. 插件侧**不应**再把 content/ 的隐藏语义当容器（速读谷已迁走；其它插件待查）。

---

## 3. 任务三：速读谷插件的其它资源管理问题

严重度：P0 = 越权/污染面大；P1 = 数据或稳定性风险；P2 = 健壮性；P3 = 观察项。

| # | 问题 | 状态 | 影响 |
| --- | --- | --- | --- |
| 3.1 | 缓存直写 `content/.cache/…`，并用 `ctx.vfs.root` 拼物理路径 | **已修** | 绕过 URI/token；污染章节库；依赖隐藏语义 |
| 3.2 | `cache_dir` 参数 = 任意绝对路径写入（含 `~`） | **已修（删除）** | 沙箱下不可接受；配置写错就落到别处 |
| 3.3 | 失败/中断留半截文件，且 `size>0` 即当缓存复用 | **已修**（截断为 0 字节，含 Ctrl-C） | 旧实现 Ctrl-C 后重启会把截断包当完整包 |
| 3.4 | 交接临时目录 `mkdtemp` 在失败路径不回收 | 待办（src） | `steps.py` 失败/Ctrl-C 不 dispose bundle → 临时目录残留 |
| 3.5 | 插件模块加载隔离 → `common` 被加载多份 | 待办（src） | 节流表分裂（取证：3 份 `_last_at`）→ 跨模块节流失效 |
| 3.6 | 缓存键只按分包序号 `p` | 待办（插件） | 站点重分包/章节范围变化 → 陈旧复用（`split-txt` 对齐校验兜底） |
| 3.7 | `split-txt` 全量载入并 join 所有分包 | 待办（插件） | 40MB 级书 → 内存峰值 ×2~3 |
| 3.8 | `add_book.py` 直写插件目录内 `sources.json` | 观察项 | 每次加书都改插件哈希 → 重新信任；`_safe()` 未处理 Windows 保留名/超长名 |
| 3.9 | 网络层自建 urllib（设计决定） | 观察项 | 保证慢速流式，但阻碍沙箱（无 host 白名单/统一超时策略，见 §4） |
| 3.10 | `meta.json` 147–158KB/本，每次全量重写 | 观察项 | 可接受；可改为逐包追加 |

### 3.4 / 3.5 的取证与说明

- **3.4**：`run_steps`（`src/pipeline/steps.py:93-131`）没有 try/finally，
  `_dispose_prev` 只在**成功产出新 bundle 后**调用 —— 任一步抛错，上一步的
  `mkdtemp` 目录就留在系统临时目录里（速读谷的 `sdg_txt_*`、其它插件的同类目录）。
- **3.5**：`PluginRoot.import_module` 每次调用都经 `_isolated_module_namespace`
  （`src/plugin/root.py:179-217/286-303`），退出时清掉本次 `sys.modules` 条目 ——
  于是同一插件的 `modules.book` / `modules.txt` / `modules.chapters` 各自持有一份
  `modules.common`。实测：

```
① 各模块持有的 common 副本数: 3   （1 = 共享）
   节流表大小: [0, 0, 0]           # 三份独立的 _last_at
```

  即"同站点 2 秒间隔"退化为**模块内**间隔；`get-book → get-txt → fill-chapters`
  切换时会出现连续请求（风控风险），`common` 里任何缓存/统计同样分裂。
  建议 core 侧修（同一插件共享一份顶层包），或提供显式的"每插件单例"注册点。

---

## 4. 任务四：插件沙箱可行性

### 4.1 现状：信任 ≠ 隔离

- 信任模型：整目录内容哈希（`src/plugin/trust.py:24-35`）＋ 一次性询问
  （`src/plugin/loader.py:87-97`）→ 通过后**在宿主进程内以全权限 import 执行**。
- 权限模型：URI 层有 token 鉴权（唯一入口，见 `src/resource/uri.py:196-281`），
  但交给插件的 `ModuleContext` 是**超集**：

  | 插件"应该"有的 | 插件现在实际拿到的 |
  | --- | --- |
  | `ctx.uri`（带 token 的 URI 门面） | ✅ `uri` |
  | 进度 / 日志 / retry / params | ✅ 同上 |
  | — | ❌ `vfs`（含 `vfs.root` → **任意 FS 路径**） |
  | — | ❌ `lock_dir` / `out_dir`（直接 Path） |
  | — | ❌ `http`（curl_cffi 实例） |
  | — | ❌ 进程级 `open/socket/subprocess/ctypes/…` |

  速读谷旧实现（用 `ctx.vfs.root` 拼缓存路径）就是这条"约定可绕"的现实案例。

### 4.2 四种加固档位

| 档 | 做法 | 能挡住什么 | 成本 / 风险 |
| --- | --- | --- | --- |
| L0 | **ctx 收窄**：拆 `ModuleContext` 为 core 视图 / 插件视图；插件只拿 `uri + progress + log + retry + params + source_ns/name`（`save_image` 这类便利封装保留） | 误用（绝大多数插件 bug） | 低；只改 `src/module/context.py` + 少量调用方；**不防故意作恶** |
| L1 | **审计钩子**：`sys.addaudithook` + "插件执行线程"标记，拒绝 `open` / `os.*` / `socket.*` / `subprocess.*` / `ctypes`；URI 桥在 core 内调用（不受限） | 进程内的恶意/越权访问（CPython 语义级） | 中；需处理 audit 事件白名单与性能；逃逸面（C 扩展、已持对象）要评估；仅 CPython |
| L2 | **WASM 沙箱**：插件模块跑在 wasm 里，能力全靠 host 函数注入 | 文件/网络/进程全部按白名单 | 高；插件需改写 + 数据编组（见 4.3） |
| L3 | **进程/OS 隔离**：每次 update 起受限子进程（Windows 受限账户/AppContainer/Job Object；Linux nsjail/容器），FS 只读挂载 + 私有可写区 | 同上 + 更粗的资源限制 | 高；部署与权限运维成本，跨平台差异大 |

> `RestrictedPython` 之类的"语言子集"只适合防误用（L0 级别），不能当安全边界。

### 4.3 L2 的两个现成参照（用户点名）

- **micropython-wasm**（Simon Willison，2026-06，alpha）：`wasmtime`（Python 绑定）加载
  编译到 WASM 的 MicroPython（WASI 端口），blob **362KB**，host 函数桥仅 78 行 C。
  要点：默认**没有文件与网络**，一切能力由宿主显式暴露；内存限制由 wasmtime 提供，
  CPU 用 fuel 配额（默认 2000 万）；用"宿主喂代码 + 阻塞取结果"的会话协议实现跨调用
  解释器状态（MicroPython WASI 构建本身只有一个入口）。作者明确标 alpha，且**Pyodide
  被排除**（Emscripten 构建，只能在浏览器/Node 跑，无法服务端嵌入）。
- **smolagents-capsule**（`mavdol/smolagents-capsule`）：把 Capsule 的 WASM 沙箱包成
  smolagents 可调用的工具（`CapsulePythonTool` / `CapsuleJSTool`），`.wasm` 随包内置。
  公开信息很少（host 能力、stdlib 子集、限额均未文档化），只适合作为"WASM 沙箱 + Agent
  工具化"的形态参照，工程选型前需读其源码与上游 Capsule。

**对速读谷插件的适配评估**（代表所有"抓取 + 解析"型插件）：

| 部分 | 能否进沙箱 |
| --- | --- |
| 纯解析（HTML 片段、目录/分包切分、去标签） | ✅ 可移植；注意 MicroPython 只有 `re` 子集、无 `dataclasses`/`typing` |
| HTTP 流式下载（限速数分钟） | ❌ 必须 host 化：沙箱内不该有 socket；应由宿主提供"流式 fetch + 进度回调"（正好对应 §3.9：core 补一个流式 `HttpHelper`，插件就不必自带 urllib） |
| 缓存读写 | ✅ 已经天然是 host 函数：`open://` / `get://` 就是现成的能力接口 |
| 进度 / 日志 | 需要 host 回调（wasm import function） |
| 产物（Chapter 列表） | 需要编组（JSON 往返即可，`Chapter` 是纯数据） |

即：**URI 改造（任务一）本身就是沙箱化的前置工程** —— 缓存、常量、图片都已经
"只能通过 URI 拿"，剩下的就是 HTTP 与临时目录这两处待 host 化。

### 4.4 建议路线（需要拍板）

- **Phase 0（现在就能做，零外部依赖）**
  1. `ModuleContext` 收窄：插件视图只暴露 `uri` / 进度 / 日志 / retry / params / 源信息；
     `vfs`、`lock_dir`、`out_dir`、`http` 仅 core/builtin 可用（需要改 `src/`）。
  2. 修 `src/plugin/root.py` 的模块隔离 → 同一插件共享一份模块实例（风控、单例都受益）。
  3. 修 `steps.py` 失败路径的 bundle 清理（临时目录不再残留）。
  4. 审计其余插件对 `ctx.vfs` / 绝对路径 / `tempfile` 的使用（速读谷已清零）。
- **Phase 1（进程内强制）**：审计钩子接入插件执行路径 + manifest 能力声明
  （`uri_permissions` 已有，可扩展为 `net_hosts` / `temp_only`）。验收标准：
  "故意插件"在 `open("/etc/passwd")`、`socket.connect`、`subprocess` 上全部被拒。
- **Phase 2（真隔离）**：core 提供**流式 fetch 能力**后，把第三方插件放到 WASM
  （micropython-wasm 或自建 host 协议）；本仓库内置/受信插件可继续走 Phase 1。
  验收标准：沙箱内无 FS/网络 API 仍能完成 `update`（速读谷为第一个试点最合适：
  它的 IO 面已经全部是 URI + HTTP 两类）。
- **不建议**：在 in-process 前提下宣称"插件是安全的"。L0/L1 之前，
  信任提示应继续按"授予全权限"表述。

### 4.5 与既有评审的关系

09-28 的 `/cr src/` 评审里还有两条**反向**越权（内容/URI 层）与本节互补：
`asset.py` cache fastpath 绕过鉴权、`/api/internal` 只看 origin 不看 runner。
沙箱要成立，两个方向都得堵：**插件拿不到多余能力**（本节）＋**URI 层不能被骗**
（既有评审）。此外 `security.py` 的 `derive`/`_norm_request`/TTL 三处高危也应
在 Phase 1 之前修掉，否则 token 边界本身不可信。

---

## 附录 A：任务一涉及的文件清单

- `plugins/shudugu.org/modules/txt.py`、`modules/common.py`
- `plugins/shudugu.org/add_book.py`、`README.md`
- `tests/test_shudugu.py`（77 passed）；全量 929 passed

## 附录 B：未决事项（等拍板）

1. 是否删除 `content/.cache/`（42.6MB，含 397/497/605 三本）。
2. 是否按 §2.3 / §4.4 向 `src/` 提改动（隐藏条目口径统一、ctx 收窄、模块隔离、
   临时目录清理、流式 `HttpHelper`）。
3. 是否启动 Phase 2 试点（速读谷 WASM 沙箱）。

---

## 5. 修复落地（2026-09-28）

除沙箱本身（Phase 1/2）外，本审计的待办项与本仓 09-28 `/cr src/` 评审清单
已全部落地；全量 `pytest -q -n auto` **998 passed**。

### 5.1 §2 / §3（内容层与插件）

| 项 | 落地 |
| --- | --- |
| §2.3 隐藏条目口径 | `VFS.count` 改走 `_candidates`（隐藏项不进、不计）、`Library.collect` 过滤 `.` 前缀路径段；`docs/internal_uri.md` 新增「内容条目：隐藏规则」 |
| 3.4 mkdtemp 残留 | `run_steps` 在失败 / Ctrl-C 时 `bundle.cleanup()`；`fetch._run_get_repo` 改 `except BaseException`；`_multipart` 失败清分片目录 |
| 3.5 模块多份加载 | `PluginRoot` 增每插件命名空间缓存（`(entry, top_pkg)` → 模块表）：同一插件的多个 ref 共享同一批模块对象，跨插件仍隔离 |
| 3.6 缓存键 | `part_identity`（URL + 标签 + 范围）+ 上次 `meta.downloaded[].identity` / `bytes` 交叉校验；无凭据 / 不符 / 大小不符 → 重下（不再只看 `size > 0`） |
| 3.7 内存峰值 | `TitleSplitter` 流式切分（逐包 `feed`），`split-txt` 不再 join 全文 + 全量行表 |
| 3.8 `_safe()` | Windows 保留名（CON/NUL/COM1…）加 `_` 前缀；超长名截断为「可读前缀 + 短哈希」 |
| §4.4-4 其它插件审计 | `lgqm.halu.lu`（`ctx.uri` / `ctx.save_image`）、`lgqm.huijiwiki.com`（纯函数，不用 ctx）、`shudugu.org`（`ctx.uri` + 临时交接目录）——无 `ctx.vfs`、无绝对路径写入 |

### 5.2 §4.4 Phase 0：ctx 收窄

`ModuleContext` 拆出 `PluginContext` 门面（见 `docs/internal_uri.md`
「模块执行上下文」）：插件只拿 `uri / constants / save_image / progress /
retry / log / spec / params / work_dir / source_ns / source_name`；
`vfs / http / lock_dir / out_dir` 仅内置模块可用。`run_steps` 按
`manifest.namespace` 分派。**仍是 L0（防误用），不是安全边界。**

### 5.3 §4.5 点名的方向性缺陷（评审同批修）

- `asset.py` cache fastpath：先经 `registry.resolve` 鉴权，再做归一
  （`\` → `/`、拦盘符 / 绝对路径 / `..`）与 `resolve()` 包含性检查；
- `/api/internal`：白名单同时校验 runner（`http(s)` 一律拒）—— 堵住
  `http://assets/...` 的 origin_type 恰好过白名单、又短路到下载队列的路径；
- `security.py`：`derive` 子集改 `_pattern_covers`（模式 vs 模式，父的 `*`
  不再被子请求 `**` 放大）、`ttl=None` 继承父截止（不再变永不过期）、
  `_norm_request` 统一 percent 解码（鉴权串 = origin 实际消费的串）；
- 同批评审项：`covers` 的 ``a/**`` 假覆盖修正、`_persist` 锁内 + 唯一临时名
  原子写、图片缓存原子写、`_SAFE_PATH` 只禁危险字符、`/api/auth/check`
  探针改 `query/@self`、`export-files` 产物名校验、`bool("false")` 修正、
  tar 成员越界拦截、`ok/info/warn/error` 转义 rich 标记。

### 5.4 未做 / 待拍板

- **沙箱本身**（§4.2 的 L1 audit hook / L2 WASM / L3 进程隔离、§4.4
  Phase 1/2、流式 `HttpHelper` host 化）—— 按指示本轮不做；
- `content/.cache/`（42.6MB）的删除：破坏性操作，保持不动
  （`python plugins/shudugu.org/add_book.py --book-id <id> --clear-cache` 可清）；
- 3.8 的「加书改插件哈希 → 重新信任」：仍按整目录哈希。要免重信任需把每书
  source 移到 `data/sources.json`，或把 `sources.json` 排除出哈希 —— 属行为
  变更，等拍板。
