<!-- SPDX-License-Identifier: AGPL-3.0-only -->
<!-- SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com> -->
# 公开 API（Facade）

`Facade` 是**对外稳定契约**：按资源域分组的成员方法、明确的返回类型、统一的
失败异常。内部 URI 语法只是实现细节 —— 需要直接拼 URI 时才用
`Facade.invoke`，而它**不保证长期稳定**（见文末「稳定性」）。

```python
from lectora.facade import Facade, FacadeError

facade = Facade(token)                       # 身份在构造期绑定
chapter = facade.content.read("Halu/0001/0001")
formats = facade.config.formats()
```

## 构造与身份

| 成员 | 说明 |
|---|---|
| `Facade(token, *, registry=None)` | `token` 是调用者身份（`TokenLike` / `None`）；`registry` 省略时惰性取 `Session.current().get[UriRegistryComponent]()` |
| `.token` | 构造期绑定的身份（`None` = 未携带，所有调用都会被拒） |
| `.bind(token)` | 换身份、共用 registry 的新 facade |
| `.invoke(uri, **params)` | 原样调用内部 URI，返回 `Response`（**Native API**，不抛异常） |

鉴权仍只在 `UriRegistry.resolve` 内发生一次（`SecurityManager.check`）：**能力
完全由 token 的权限模式决定**，Facade 不做第二套判定、也不持有环境（assets 根 /
Library / 任务目录都由 origin / runner 从 `Session` 取）。

## 子域

### `facade.content` — 章节与目录

| 方法 | 返回 | 说明 |
|---|---|---|
| `read(rel="", *, raw=False)` | `Chapter` | 读节点（章节或目录，看 `is_dir`）；`raw=True` 不渲染 HTML / 纯文本，也不触发占位符展开 |
| `root(*, raw=False)` | `Chapter` | 库根（≡ `read("")`） |
| `exists(rel="")` | `bool` | 只把 `not_found` 当 `False`，其余失败照常抛 |
| `children(rel="", *, offset=0, limit=250)` | `ChildrenView` | 直接子条目（分页视图） |
| `iter_children(rel="", *, offset=0, limit=0)` | `ChildrenStream` | 惰性子条目流（`limit=0` 全量） |
| `search(q, *, offset=0, limit=100)` | `SearchResult` | 标题 / 路径子串搜索（`total` 为命中总数） |
| `iter_search(q, *, offset=0, limit=0)` | `SearchStream` | 搜索惰性流：`total` 为 `None` 表示边扫边出，走完后 `count` 即命中总数 |
| `count(rel="")` | `int` | 该节点下的章节数（`""` = 整库） |
| `counts(rels)` | `dict[str, int]` | 多条路径逐个计数 |
| `nav(rel)` | `NavResult` | 同目录上一章 / 下一章（`prev` / `next` / `index` / `total`） |

### `facade.assets` — assets 区读写

路径首段决定物理区：`sources/<ns>:<name>/`、`plugins/<ns>/`、
`modules/<ns>:<name>/`、`shared/<name>/`、`cache/`、`local/`，其余落 `assets/` 根。

| 方法 | 返回 | 说明 |
|---|---|---|
| `get(path)` | 二进制句柄 | 文件类内容的统一形态（调用方负责关闭） |
| `read(path, *, encoding="utf-8")` | 文本句柄 | 强制只读 |
| `open(path, *, mode="rb", encoding=None, buffering=None, newline=None)` | 句柄 | 写模式会自动建父目录 |
| `json(path)` | `JsonFile` | dot-accessor；文件不存在给空 `{}`，写回靠 `flush()` |
| `field(path, dot)` | 任意值 | 取 JSON 字段（`file$dot`） |
| `urls(path, *, rel="")` | `list[str]` | base 列表拼成候选 URL（每项是**目录**前缀） |
| `exists(path)` | `bool` | 只把 `not_found` 当 `False` |
| `delete(path, *, recursive=False)` | `dict` | 删文件 / 目录（目录必须 `recursive=True`） |
| `write_text(path, text, *, encoding="utf-8")` | — | 覆盖写入（建父目录） |
| `write_bytes(path, data)` | — | 同上，字节 |
| `save_image(data, cache_key)` | `str \| None` | 写进 `cache/`；非图片 / 超限 → `None` |

`open://` / `delete://` / `json://` / `read://` 都不在默认权限集里：要写就得在
token 的权限声明里显式给出。

### `facade.config` — 配置内容

| 方法 | 返回 | 说明 |
|---|---|---|
| `exports()` | `JsonFile` | 导出配置视图 |
| `formats()` | `list[dict]` | 导出格式定义（`id` 为 `ns:bare`，含 pipeline） |
| `field(dot)` | 任意值 | 取导出配置字段（`exports$dot`） |

其它配置域（server / tasks / log …）没有 URI 入口，属宿主内部装配。

### `facade.fonts` — 本机字体

| 方法 | 返回 |
|---|---|
| `local()` | `list[FontFace]`（`family` / `path` / `index` / `cjk`） |

### `facade.external` — 外部 URL

| 方法 | 返回 | 说明 |
|---|---|---|
| `url(target)` | `str` | 走一遍 origin（统一权限与日志），**不下载** |

### `facade.tasks` — 任务

| 方法 | 返回 | 说明 |
|---|---|---|
| `list(*, kind="", state="")` | `list[TaskSnapshot]` | 按启动时间倒序 |
| `get(kind, key)` | `TaskSnapshot` | 单个任务快照 |
| `field(kind, key, dot)` | 任意值 | 快照字段 |
| `open_file(kind, key, name)` | 二进制句柄 | 任务产物（限 product 目录内） |
| `types()` | `list[TaskTypeView]` | 可用的任务创建类型 |
| `schema(type_id, *, params=None)` | `TaskTypeSchema` | 某类型的表单描述（随表单值动态计算） |
| `create(type_id, *, params=None, copy_to="")` | `TaskCreated` | 按类型校验并提交任务；`copy_to` 仅供服务端宿主传输出目录 |
| `cancel(kind, key)` | `TaskSnapshot` | 协作式取消 |
| `delete(kind, key)` | `bool` | 删除任务（运行中先取消，收尾后清理） |

**任务句柄**（`wait` / 进度 / `product_dir`）不在 Facade 里 —— 那是宿主内部调度，
只对 CLI 导出链开放。

### `facade.tokens` — 令牌

| 方法 | 返回 | 说明 |
|---|---|---|
| `list(*, name="", kind=None)` | `list[TokenInfoView]` | 已排除 ROOT 与 `internal:` 身份；`name` 按区过滤 |
| `query(token)` / `query_self()` | `TokenInfoView` | 按 token 的限定名 / 自身查询（URI 不含密文） |
| `query_digest(digest_prefix)` | `TokenInfoView` | digest 前缀（≥8 位、全局唯一） |
| `derive(kind, name, permissions, *, ttl=None, note="")` | `TokenStr` | 由当前身份派生（`kind=root` 不允许）；`name` 必传，取值 `None` = 随机段；权限只能收窄 |
| `test(token, uri)` / `test_self(uri)` | `bool` | 该 token 是否被授权访问 `uri` |
| `covers(token, permissions)` / `covers_self(...)` | `bool` | 是否**完整覆盖**这些模式（保守判定） |
| `renew(token)` / `renew_self()` | `TokenInfoView` | 按 token 自身策略续期 |
| `revoke(name)` / `revoke_self()` | `bool` | 按名字区撤销（该名及全部后代） |
| `prune()` | `int` | 清理过期 token |

`list` / `prune` 不在默认权限集里，需要显式授权。

### `facade.contributions` — 登记项

| 方法 | 返回 | 说明 |
|---|---|---|
| `list(*, layer="all", kind="", ns="")` | `list[ContributionView]` | 层 ∈ `all` / `static` / `dynamic` |
| `info(kind, ns, bare, *, layer="all")` | `ContributionView` | 单条视图（模块的 `data` 即 `ModuleView`） |
| `field(kind, ns, bare, dot, *, layer="all")` | 任意值 | 载荷字段下钻 |
| `add(kind, ns, bare, data, *, name="", description="")` | `ContributionView` | 写 / 同名覆盖动态层（返回含 `replaced`） |
| `remove(kind, ns, bare)` | `dict` | 只删动态层 |

写侧另有两道约束：数据型类别白名单（origin 判定）、脚本 token 的命名空间在签发
期钉死（未钉死的 contribution 写模式在派生时丢弃）。

## 错误契约

成功返回数据；**失败一律抛 `FacadeError` 子类**，异常对象携带原始 `Response`：

```python
try:
    chapter = facade.content.read("Halu/0001/0001")
except FacadeNotFound as e:
    ...                     # e.code / e.message / e.uri / e.response
```

| 子类 | `code` | 典型场景 |
|---|---|---|
| `FacadeUnauthenticated` | `unauthenticated` | 未携带 token / 无法识别 / 已过期 |
| `FacadeUnauthorized` | `unauthorized` | token 未被授权访问该资源 |
| `FacadeNotFound` | `not_found` | 章节 / 文件 / 任务 / 字段 / token / 登记项不存在 |
| `FacadeMalformed` | `malformed` | 参数或路径形态非法（含 Facade 侧校验） |
| `FacadeUnsupported` | `unsupported` | 不支持的 runner / origin / 操作 |
| `FacadeInternal` | `internal` | 环境缺失、IO 异常等 |
| `FacadeBusy` | `busy` | 保留码，当前未使用 |

`FacadeError.local(code, message)` 用于 Facade 侧参数校验，同样归入本异常族
（`origin="facade"`）。未知 `code` 回落 `FacadeError` 基类，不隐藏错误。

## 稳定性

- **稳定契约**：`Facade` 与各子域的方法签名、返回类型、`FacadeError` 分类。
- **不稳定**：`invoke(uri, **params)` 直接暴露内部 URI —— 类似 Windows Native
  API，**不保证 URI 语法长期可用**；升级可能改 runner / origin / path，依赖它
  就要接受随之调整。
- 权限模式（`get://...` 这类字符串）同样是内部实现：给 token 授权时按资源
  语义理解，不按 Facade 方法名猜。

## 权限要点

- 章节导航（`content.nav`）走 `library://content/...`，因此「阅读正文与目录」的
  权限组需要同时含 `get://content/**` 与 `library://content/**`（内置默认组已
  如此）。
- 写路径（`open://` / `json://` / `delete://`）、`get://security/**`、
  `get://contribution/**`、`read://` 都不在默认权限集里，必须在 token 的权限
  声明中显式给出。

## 谁在用

| 调用方 | 用法 |
|---|---|
| Web 阅读器（`src/lectora/webview/`） | 全部端点经 Facade；`/api/internal` 资源代理仍走 `AssetStore`（SSRF 白名单是它自己的边界） |
| CLI（`src/lectora/components/cli/commands/`） | `browse` / `list` / `read` / `export` 目标枚举 / `tokens` / `contributions` / `scripts` |
| 插件模块与脚本 | `ctx.reader`（模块） / `ctx.reader`（脚本）即 Facade，是插件**唯一**的资源通道 |
| 内置模块（`src/lectora/components/module/builtins/`） | 内部实现，可直接用 `ctx.vfs` / `ctx.http`，不经 Facade |
