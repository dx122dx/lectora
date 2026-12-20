<!-- SPDX-License-Identifier: AGPL-3.0-only -->
<!-- SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com> -->
# URI 规范

## 目标

把章节 md 里的**无头链接**在归一化时钉死为内部 URI；
把资源定位推迟到渲染时刻，由**单例 Registry** 按 `(runner, origin_type)` 分派。

同步防御 SSRF——后端只代理内部 origin，其余交给浏览器。

## 语法

    <runner>://<origin_type>/<path>[?<query>]

- `runner`      ∈ `get` / `read` / `open` / `json` / `url-bases` / `library` / `delete`
- `origin_type` ∈ `assets` / `content` / `external` / `config` / `fonts` /
  `task` / `security` / `contribution`
- `path`        由 origin_type 解析；`query` 原样交 runner

例：

    get://assets/sources/lgqm.halu.lu:lzjluzijie/constants.json$halu.image_bases
    url-bases://assets/sources/lgqm.halu.lu:lzjluzijie/@halu.image_bases?path=1001/wx.webp
    get://assets/cache/abc123.png
    get://content/Halu/1001/0001
    get://external/http%3A%2F%2Fexample.com%2F

## 分层

    归一化：              pick-content → 写 constants + 改写 md 无头链接 → url-bases://
    渲染（stream=True）：  AssetStore.render_markdown → /api/internal?uri=<encoded>
                          浏览器并发拉取 → server 解析 → 本地文件
    渲染（stream=False）： AssetStore.render_markdown → store.local → file://（导出）
    基础设施：            Parser / UriRegistry / Runner / parse_resource
                          AssetStore / JsonFile / links / SecurityManager

**对外契约是 Facade，不是 URI**：webview / CLI / 插件上下文都经 `Facade`
（`src/lectora/facade/`，见 [facade.md](facade.md)）访问资源，本文的 URI 语法是它的
内部实现。只有 `Facade.invoke` 直接暴露 URI，且不保证长期稳定。新增能力时
先想"Facade 的哪个子域加方法"，再决定 URI 形态。

## origin_type 分类（白名单）

    INTERNAL_ORIGINS  = frozenset({"assets", "content"})
    EXTERNAL_ORIGINS  = frozenset({"external"})

| 类别 | 判定 | 处理 |
|---|---|---|
| **内部** | `origin_type ∈ INTERNAL_ORIGINS` | 后端代理：`/api/internal` / registry / 下载 |
| **外部** | `origin_type == "external"` | 浏览器处理，后端**不代理** |

判定是**白名单**——只有 `assets` / `content` 会被后端解引用；其余（未知 origin / 无 scheme / `data:` / `mailto:` / `#`）一律不代理。

`http` / `https` 不是 origin，也不是内部协议；用户 md 里的 `http://...` 由 `is_external` 判定（`src/lectora/utils/uri_classify.py`）→ 浏览器原样加载。

## Runner × origin_type 矩阵

| runner | assets | content | external |
|---|---|---|---|
| `get` | bytes / JSON 字段值 | 章节定位（dict） | URL（不下载） |
| `read` | file handle（文本） | — | — |
| `open` | file handle（写） | — | — |
| `json` | JsonFile（dot-accessor） | — | — |
| `url-bases` | list[str] 候选 URL | — | — |

`—` 表示未注册；`UriRegistry.resolve` 返回 `unsupported`。

## Path 约定（按 origin_type）

### assets

物理布局由 `AssetRef.category` 决定（`src/lectora/components/resource/origins.py::AssetRef.locate`）：

| path 首段 | category | 物理路径 |
|---|---|---|
| `sources/<ns>:<name>/<rel>` | sources | `assets/local/sources/<ns>/<name>/<rel>` |
| `plugins/<ns>/<rel>` | plugins | `assets/local/plugins/<ns>/<rel>` |
| `modules/<ns>:<name>/<rel>` | modules | `assets/local/modules/<ns>/<name>/<rel>` |
| `shared/<name>/<rel>` | shared | `assets/shared/<name>/<rel>` |
| `cache/<rel>` | cache | `assets/cache/<rel>` |
| `local/<rel>` | local | `assets/local/<rel>` |
| 其它 | raw | `assets/<rel>` |

### content

`<rel>`（无 `sources/` 前缀）：origin 调 `session.get[LibraryComponent]().get_md(rel)`，产出 **Chapter**（dict）。
目录与章节**同类型**（用 `is_dir` 区分），空 rel → 根。

`?raw=1`：不渲染 HTML / 纯文本，也**不触发占位符展开**（`vfs.read(rel, load=False)`），
给"要原文、不要副作用"的调用方（CLI 读、导出目标枚举）。产出的 Chapter 只有
`path / name / title / meta / body / chain / is_dir`。

`library://content/<rel>?query=nav` 给同目录的上一章 / 下一章
（`prev` / `next` / `index` / `total`）；它走 `library` runner，因此授权需要
`library://content/**`。

### external

URL 整体（已 unquote）：origin 产出 `Url`（`str` 子类），`get` 返回 `kind="url"`，**不下载**。

### config / fonts / contribution / task

| path | 产出内容 |
|---|---|
| `config/exports` | `JsonFile` |
| `config/exports$formats` | value（格式定义原文，`name` 为 `ns:bare`） |
| `fonts/local` | `list[FontFace]`（本机字体清单，见 `src/lectora/components/resource/fonts.py`） |
| `contribution/all/list[/<kind>[/<ns>]]` | `list[ContributionView]`（静态 + 动态**合并读**，动态层覆盖同 id） |
| `contribution/all/info/<kind>/<ns>/<id>` | `ContributionView`（`data` = 类别载荷，模块即 `ModuleView`） |
| `contribution/all/info/…/<id>/<字段>` | value（逐段下钻**载荷**；`$<点路径>` 同义） |
| `contribution/static/list` `info/…` | 同上，只读声明层（内置 + 插件自带） |
| `contribution/dynamic/list` `info` `new` `remove/…` | 同上；`new` / `remove` 可写（须显式授权） |
| `task/item/<kind>/<key>` | `JsonFile`（`TaskSnapshot`；kind ∈ export / source / placeholder / script / image-cache） |
| `task/item/<kind>/<key>$<dot>` | value |
| `task/item/<kind>/<key>/<fname>` | `Path`（来自快照 `files`，限该任务 product 目录内） |
| `task/list?kind=&state=` | `list[TaskSnapshot]`（按启动时间倒序；已请求删除的任务隐藏） |
| `task/types` | `list[TaskTypeView]`（可用的任务创建类型：当前 `export` / `update`） |
| `task/type/<type>/schema?params=` | `TaskTypeSchema`（按当前表单值计算动态字段；`params` 为表单值对象） |
| `task/create/<type>?params=` | `TaskCreated`（按类型校验并提交任务，返回创建的 `TaskRef` 列表；更新类型可为空并带说明） |
| `task/cancel/<kind>/<key>` | `TaskSnapshot`（请求取消，协作式） |
| `task/delete/<kind>/<key>` | `bool`（删除任务：结束态立刻清理记录与产物；运行态先取消、收尾后清理） |

任务 key 段一律 `quote(safe="")`（章节 rel 含 `/`）；快照字段见
`src/lectora/components/task/model.py::TaskSnapshot`（state / phase / stages / done / total /
current / message / logs / error / files / elapsed / persistent）。

任务元数据写入 `tasks/index.json`：进程重启后已结束任务仍可查询与下载；
重启时的 running / pending 半成品会被清理。网页导出产物使用较短的
`tasks.web-product-ttl`，每次读取产物都会刷新活跃时间，长期不访问后回收。

## 内容模型：origin 产出内容，Runner 只校验类型

    Parser    只做语法切分（runner / origin_type / path / query）
    origin    path + ctx → **内容**（Path / value / Chapter / JsonFile / Url）
    Security  唯一鉴权点（SecurityManager.check）
    Runner    只判断"收到的内容是否合法"（isinstance），产出 Response

产出什么**不由 Runner 意志转移**：`assets/x` 产出 `Path`，`assets/x$a.b` 产出
value，都由 origin 决定；Runner 不认识 origin-type 与 path。文件类内容统一
返回**归一成绝对路径后 open 的 IO**（`f.name` 可用，调用方负责关闭）。

## `@` / `$` 后缀（只对 `get` / `url-bases` 生效）

    @<dot>             ≡ constants.json$<dot>          （path 开头）
    <dir>/@<dot>       ≡ <dir>/constants.json$<dot>    （最后一段开头）
    <file>$<dot>       → 解析 file 后点分取值
    <file>             → 无后缀：返回 Path（get → open 的 IO）
    <dir>/             → 追加默认文件名
    ""                 → 只返回默认文件名

`dot` 是 `.` 分隔的键路径（`a.b.c`）。

## Response

    @dataclass
    class Response:
        kind: str = "error"      # bytes / url / urls / json / open / content / value / stream / error
        uri: ParsedURI | None = None
        data: Any = None

| kind | data |
|---|---|
| `open` | file handle（**文件类内容的统一形态**，绝对路径，可用 `f.name`） |
| `bytes` | 文件字节（文件类内容统一走 `open`） |
| `url` | 单个 URL（external / 新建任务的 URI） |
| `urls` | 候选 URL 列表（url-bases） |
| `json` | `JsonFile` |
| `content` | 章节 dict |
| `value` | JSON 字段值 / token 字符串（TokenStr） |
| `stream` | `ChildrenStream` / `SearchStream`（`total` + 惰性迭代器；`library://content/…?query=children\|search&iter=1`，handler 逐行写出 NDJSON；`query=nav` 是普通 `value`） |
| `error` | `ErrorInfo`（`code` / `message` / `origin` / `extra`） |

失败响应的唯一构造入口是 `Response.fail()`；消费方读 `resp.data["code"]` /
`resp.data["message"]`。

## 鉴权（SecurityManager）

单例 `SecurityManager`：token → 一组**已授权 URI 权限模式**（gitignore 风格通配符）。

`UriRegistry.resolve` 每次分派前调用 `SecurityManager.check(token, uri)`：

- **fail-closed（无开关）**：未携带 / 未识别 / 过期 / 不落在任一模式内 —— 一律拒绝；
- 鉴权通过后才解析 path（未授权请求不透露任何布局信息）。

**token 文本** = `{kind}:{name}:{data}`：`kind` 是枚举前缀，`data` 是
`secrets` 生成的随机串（不含 `:`），`name` 是**限定名**——现存 token 内唯一、
分层（每段限字母数字与 `-_.~:@`）。ROOT 的名字恒为 `""`（文本形如
`root::<data>`）；其余 token 名字非空，且**必定以父 token 的名字为段前缀**
（`component/cli` → `component/cli/tokens`，不会出现 `component/cliaaa`）。

派生时 `name` 给的是**相对父名的一段**（可含 `/`）；给 `None` 由 manager
生成随机段。显式名已被现存 token 占用 → `ValueError`（过期 / 吊销后名字释放，
可再用）。撤销只按**名字区**：撤该名及其全部后代，没有单枚撤销。

**ROOT** 由 `SecurityManager.take_root()` **一次性取走**（第二次调用抛错；
manager 手里只剩 digest+元数据，**无法重建**该 token）。`SecurityComponent`
装配时取走并交 `Session` 私有持有至收尾；其余 token 都由它派生
（`component/<field>`、`script/<ns>/<id>/<随机段>` 等），运行期没有途径再造一枚 root。
它只是持有通配符授权的**普通 token**（没有 kind 特判，可直接使用）；
**其余所有 token 都由它派生**：`kind=root` 不可派生（没有"再造一枚 root"的
途径），也不存在"无父签发"的入口。

    ROOT_PERMISSIONS（gitignore 风格）
    *://**                         任意 runner 的任意路径
    get://content/**                所有 content 子目录
    get://security/tokens/*/@self   任意 self token 操作
    get://security/**/@self         任意以 @self 结尾的路径

匹配语义（`SecurityManager._matches`）：`*` 不跨 `/`，`**` 跨 `/`，`?` 单字符；
请求串与模式**整串 fullmatch，只有这一种语义**——没有隐式"目录/前缀"覆盖
（``xxx/`` 只匹配它自己；覆盖后代必须显式写 ``xxx/**``），模式原样保存、
不做任何归一。**授权模式一律称 permission / 通配符，不叫 "name"** ——
`name` 一词专指 token 文本里的限定名（`{kind}:{name}:{data}`）。

**否定权限**：模式以 `!` 开头表示拒绝（如 `!get://content/secret/**`）。
判定顺序是**先否定、后允许**：命中任何否定模式即拒绝，即使同时命中允许；
既未命中允许也未命中否定 → **默认拒绝**（fail-closed，无开关）。否定只
收紧权限，因此 `derive` 允许任意否定项，并会把**父的否定继承给子 token**
（子 token 不能借派生绕开父的限制）；正向模式仍必须是父正向集合的子集。

**覆盖判定**（`SecurityManager.covers`）：判断"某组模式是否被该 token
**完整覆盖**"（逐条都要覆盖），供网页端「权限组可用性」的 ✓/✗ 标记使用。
判定按 `/` 分段做**保守**比较（`*` 覆盖单段、`**` 覆盖多段、两个字面量
不同即判不相交），只在能证明覆盖时给 `True`，证明不了即 `False`；否定
模式与目标**相交**时同样判为不覆盖。`!x` 要成立，要求 token 也带能覆盖
`x` 的否定。

**类型流转（不得 `TokenStr` 与裸 `str` 混用）**：传送一律 `TokenLike` /
`TokenLike | None`（`Token` 与 `TokenStr` 的结构类型，`security/manager.py`）；
文本 → token 只在边界经 `TokenStr.of()`（cookie / pipeline JSON / URI path）；
token → 文本只在出界时 `str(token)`；digest 一律 `TokenDigest`
（`TokenDigest.of` / `.digest()`，`blake2b(完整 token 原始字节)`）。

### CLI 身份（cli / placeholder）

ROOT 只作为派生根；命令层不再直接使用 ROOT：

- `cli`：`runtime`、name=`component/cli`，能力与 ROOT 等价（CLI 是进程
  所有者，需覆盖任意源/脚本/导出模块声明的权限）；管理/写路径用它。
  命令树各节点从最近的有身份祖先派生，名字是祖先名字 + 节点相对路径。
- `placeholder`：由 ROOT 派生的最小权限 token（name=`component/library`），
  只随内容库装配交给占位符流水线（建任务、派生子 token）。

**不含** `open://` / `json://` / `read://` —— 那些是写路径，由 source /
placeholder / scripts 从 `cli` 另行派生。运行期环境不含任何 token；
身份一律由调用方显式传参（CLI 命令树按节点声明的 `permissions` 逐层派生）。

### security origin（URI 化 token 管理）

`get://security/tokens/<op>/...`（runner=``get``）：

    derive/<tokenKind>[/<name>]/?permissions=a,b[&ttl=s][&note=n]
        由**当前调用者**派生：`<name>` 是相对调用者名字的一段（省略 =
        manager 生成随机段）；permissions 必须在其授权范围内；
        kind=root 禁止（ROOT 是启动级凭证，不可经 URI 复制）
    query/<name>              token 元数据（digest 口径之外的公开项）
    test/<name>/?uri=xxx      该 token 是否授权 uri（bool）
    covers/<name>/?permissions=a,b   该 token 是否**完整覆盖**这些
        权限模式（逐条都要覆盖；保守判定，证明不了即 False）→ bool
    renew/<name>              按自身策略续期 → 新元数据（不可续期 → 401）
    revoke/<name>            按名字区撤销（该名及其全部后代）→ bool
    list[?name=&kind=]       列出非 ROOT / 非 internal 的 token（name 按区过滤）
    prune                    清理过期 token → int
    query/@digest/<digestPrefix>    按 digest 前缀查单条（全局唯一）
    <op>/@self               目标锁定为调用者自身（需对应 @self 模式显式授权）

`<name>` 是**限定名**（唯一、字面路径段），URI 里不放 token 密文；因此按区
授权模式（`.../query/component/cli/**`）天然成立。`@digest` **只允许 query**
（不得发放 / 续期 / 提权 / 按枚撤销）；digest 前缀至少 8 位，全局唯一（名字
唯一后无需再按区限缩）。撤销没有"单枚"形态：`revoke/<name>` 撤该名字区，
`@self` 撤调用者自己的名字区。`list` / `prune` 不在默认权限集，只有显式授权
（ROOT/CLI）可用。

### contribution origin（URI 化登记项管理）

`get://contribution/<layer>/<verb>/<kind>/<ns>/<id>`（runner=``get``）：

    all/list[/<kind>[/<ns>]]          静态 + 动态**合并读**（动态层覆盖同 id）
    all/info/<kind>/<ns>/<id>         一条的视图（data = 类别载荷，模块即 ModuleView）
    all/info/<kind>/<ns>/<id>/<字段>…  逐段下钻**载荷**（`$<点路径>` 同义）
    static/list[/<kind>[/<ns>]]       内置 + 插件声明（**只读**）
    static/info/<kind>/<ns>/<id>
    dynamic/list[/<kind>[/<ns>]]      本地追加层（data/plugins/<id>/contributions.json）
    dynamic/info/<kind>/<ns>/<id>
    dynamic/new/<kind>/<ns>/<id>?data=<条目 JSON>[&name=…][&description=…]
                                     写入 / 同名覆盖（返回 replaced）
    dynamic/remove/<kind>/<ns>/<id>   删除（返回 removed）

视图 = `{id, name, desc, kind, ns, source, data}`：**id** 是唯一标识；
**name** 是供人读取的字符串（可空，空时由消费方在**展示层**回落 id 的裸名部分）；
**desc** 是一句话说明（不放名称）。

- `kind` 收**单数**类别名（`module` / `bundle` / `source` / `format` / `script`）；
- 身份是 `ns` / `bare` **两段**，视图带 `id = "ns:bare"`：
  `{"id","kind","ns","bare","description","source","data"?}`；
- **鉴权同其它 URI**：`get://contribution/...` 不在任何默认权限集里，必须显式声明。
  写侧只放行数据型类别；脚本 token 的 contribution 写权限在**签发期**按自身 ns
  收敛（未钉死命名空间的模式直接丢弃，见 `derive_script_token`）；
- `ctx.contribute(kind, ident, data)` 就是 `dynamic/new` 的薄包装 —— 写路径只有这一条。

### web 端点（routes.py / server.py）

handler **不做任何授权判定**：只构造 `uri + token` → `resolve` → 按
`resp.data["code"]`（`ErrorInfo`）翻译状态码（`unauthorized` /
`unauthenticated` → 401，`malformed` / `unsupported` → 400，`internal` →
500，其余 → 404）。鉴权只发生在 `resolve` 内部，webview 层里没有
`_is_authed` / token 比较之类的分支。

浏览器 cookie 里的 token 由 `POST /api/auth/request` 在控制台确认（人工核对
码，见下）后**从入口授予的 `cli` 身份派生**（persistent，名字取随机段）
并 `Set-Cookie` 下发；非 TTY 场景 fail-closed，前端提示"授权失败"。
persistent token 落盘在 `data/lock/tokens.json`（只存 digest + 元数据），
cookie 带 `Max-Age`（`server.auth.cookie-days`，0 = 会话级）—— 服务端 /
浏览器重启后授权依然有效。

列表端点的 **NDJSON 流**（`/api/tree`、`/api/node`、`/api/search`）：**无条件
流式**（没有 `?stream=1` 开关）。先 `resolve` 鉴权（未授权仍是普通 JSON
401 / 403 / 404，**不进入流**），成功后才写第一字节；响应
`Content-Type: application/x-ndjson`，**不写 `Content-Length`**（HTTP/1.0 靠
`Connection: close` 界定消息体；若将来改用 HTTP/1.1 必须同时换成 chunked）。
行协议：

    {"total": 1818}                  # 首行（/api/tree 为 {"root": …, "total": …}）
    {"kind":"md","name":"0611", …}    # 每行一个条目（TreeNode / SearchHit 同构）
    {"total": 95}                     # 可选尾行：首行报不出总数时补发（紧邻 done 之前）
    {"done": true}                    # 末行
    {"error": "…"}                    # 中途异常（状态码已发出，前端按失败处理）

`/api/search` 的首行 `total` 可能是 `null`：索引未建好时命中是**边扫边出**的
（一条一条读、一条一条发，不等整库扫完），总数只能在扫完后作为尾行补发。
首行已知总数（空查询）时不发尾行。

`offset` / `limit` 只作**断线续传**兜底；`typecheck` 模式逐行校验条目类型。
`/api/node`、`/api/chapter` 的 `path` 参数**必须存在**（空值 = 根目录）；
参数缺失（例如误写成 `?children=…`）→ 400，不会被当成根目录。

授权管理面（前端「授权」按钮的面板）：

    GET  /api/auth/info     当前授权摘要（resolve ``query/@self``）；
                            无 cookie / 未识别 / 已吊销 / 无 @self 授权 → 200 + authorized=false
    GET  /api/auth/covers   权限组可用性：``?permissions=a,b`` → ``{"covered": bool}``
                            （resolve ``covers/@self``）；未携带 token → 200 + false，
                            识别但无 @self 权限 → 401
    POST /api/auth/revoke   撤销当前 token（resolve ``revoke/@self``）+ 清 cookie
                            （``Set-Cookie … Max-Age=0``）；成功后前端强制刷新界面

二者都要求 token 持 ``get://security/tokens/*/@self``（内置 ``manage`` 组，required）。

申请流程：

1. 权限组在 `config.json` 的 `server.auth.groups` 里定义：组名 →
   `{label, permission[], type}`；`permission` 是 gitignore 风格**通配符**
   列表（整串 fullmatch；覆盖某目录要写 `/**`），`type` ∈ `required`
   （必选）/ `default`（默认勾选）/ `optional`（默认不勾）；
   未配置时使用内置默认组，配置后**整体覆盖**；
2. `GET /api/auth/permissions` 返回组菜单（`id` / `label` / `permission` /
   `type`），前端按 type 渲染勾选框（required 锁定）；
3. 前端把勾中的组名放进 `POST /api/auth/request` 的 `{"groups": [...]}`
   发给后端，**后端在控制台询问里能看到前端勾了什么组**；组名 →
   通配符的映射只在服务端（组定义来自 config），客户端无法自造通配符；
   `required` 组始终授予、未知组名丢弃；全部组都不可用 → 400；
4. 申请还必须带 `code`（**人工核对码**，浏览器窗口**始终**显示）与
   `client_id`（前端每次页面加载生成的随机串）：位数由
   `server.auth.asking-code.length` 决定 —— `0` = 不使用核对码（退回 y/N
   确认），正数 = N 位数字（负数、超过 64 都在配置期报错；位数要人工手敲，
   且前端会按位数分配内存）；需要时码缺失 / 位数
   不符 → 400。终端要求**手敲**浏览器窗口显示的号码，错即拒绝；
   `shown-in-console`（默认 true）控制是否把号码打印到控制台。码只用于
   **人工比对**（防止误批准别的窗口 / 客户端），不是鉴权因子；
   `client_id` 只作询问分组键，同样不是授权因子（形态非法 → 视作独立客户端）；
5. 询问走 `_AUTH_GATE`：**同一 `client_id` 的并发申请只弹一次**，其余挂起
   并复用同一次决定（同 client 但核对码不一致 → 拒绝）；**异 `client_id`
   排队**，等当前询问结束后用自己的码**单独再问一次**。**共享的是「用户
   决定」而不是 token** —— 每个申请按自己的权限组各自派生 token
   （不同权限组绝不混发）。

### source token

每个 source 一份（`pipeline/source.py::download_source`），**由入口授予的 `cli`
身份派生**（ephemeral + TTL，执行结束即吊销）：

    get://assets/
    get://content/
    open://assets/cache/
    json://assets/sources/<ns>:<name>/
    open://assets/sources/<ns>:<name>/
    json://assets/plugins/<ns>/
    open://assets/plugins/<ns>/
    json://assets/modules/<ns>:*/
    open://assets/modules/<ns>:*/

`json://` / `open://` 限定在本源自己的三个区域（都落在 `assets/local/` 下）：
`sources/<ns>:<name>/`（constants 等）、`plugins/<ns>/`（插件级共享，如站点域名列表）、
`modules/<ns>:*/`（本插件各模块区，如分包缓存；段内 `*` 匹配模块名——模块 URI 的
`<ns>:<name>` 是一整段，写成 `modules/<ns>/**` 匹配不到）；跨插件写入不给权限。

## 归一化（pick-content）

| md 中 src | 归一化结果 |
|---|---|
| `https://...` / `http://...` / `//...` / `data:` / `mailto:` / `#...` | **原样** |
| `/1001/0001/01.webp` | `url-bases://assets/sources/<ns>:<name>/@halu.image_bases?path=1001/0001/01.webp` |
| `1001/0001/01.webp` | 同上（剥前导 `/`） |
| `./foo.webp` | 同上（去 `./`） |
| `../foo.webp` / 路径含 `..` | **报错** |
| 已是 `get://` / `url-bases://` | **原样**（幂等） |
| 空 src | 原样 |

**data URI**：解码 → 落盘 `assets/cache/<hash>.<ext>` → 改写为 `get://assets/cache/<name>`。

**归一化策略由插件决定**（`plugins/lgqm.halu.lu/modules/pick_content.py` 的 `_URL_BASES_PREFIX` / `_CONSTANTS_KEY`），基础设施只提供 `find_urls` / `is_headless` / `join_urls`（`src/lectora/components/resource/links.py`）。

## 渲染（两种模式）

### stream=True（网页）

`store.render_markdown(md, ctx, stream=True)`（`store` 即 `AssetStore`）：

- `origin_type ∈ {assets, content}` → `/api/internal?uri=<encoded>`
- 其余（`external` / `data:` / `http(s)` / `mailto:` / `#` / 无 scheme）→ 原样
- **不下载、不查缓存**——纯字符串处理，HTML 立即返回

浏览器并发拉 `/api/internal?uri=...`：

1. server 解析 uri → `origin_type` 白名单：只允许 `assets` / `content`
2. `AssetStore.local(uri, lib, allow_download=True)` → 命中 / 下载 / 404
3. server 返回本地文件

章节加载时 server 会**整批 submit**（HTML 里所有内部 URI）——下载进度显示为 `image-cache · warm`。

### stream=False（导出）

- `data:` → 保留内联（不落盘）
- 其余 → `store.local(src, ctx)`：
  - 命中 / 下载成功 → `file://`（给 weasyprint / EPUB 打包器）
  - 失败 → `<span class="img-missing">🖼 图片加载失败</span>`
- `allow_download=False`（如 `--no-warm-images`）→ 只查缓存，未命中即占位符

## SSRF 防护

**唯一后端代理入口**：`/api/internal?uri=...`。

- 参数只接受 `origin_type ∈ {assets, content}` **且 `runner ∉ {http, https}`**
  （`routes.py` 白名单过滤）。只查 origin_type 不够：`http://assets/...` 的
  origin_type 恰好是 `assets`，而 `AssetStore.resolve_as_asset` 对 `http(s)`
  会短路到下载队列、绕过 registry/SecurityManager —— 未鉴权也能让后端发
  外部请求并回读结果
- 用户 md 里的 `get://external/http%3A%2F%2F169.254.169.254%2F` → registry 有 `(get, external)` runner，但 `/api/internal` 已在 origin_type 层拒掉 → **后端不接触**
- 用户 md 里的 `http://169.254.169.254/` → 原样交给浏览器（沙箱、CORS、混合内容限制）→ **后端不接触**
- 未来新增 runner / origin → 需显式注册 + 显式授权，不会自动进来

**`AssetStore.local` 的信任模型**：

- **web**：已被 `/api/internal` origin 白名单挡在门外，只有内部 URI 会进来
- **导出**：读已落盘的 md；`http` 直链是内容作者的显式意图，非用户实时输入

## 目录结构

    assets/
      cache/                            远程 / 内部 bytes 缓存（含 data URI 落盘）
      local/sources/{ns}/{name}/constants.json
      local/plugins/{ns}/               插件级数据（如站点域名列表）
      local/modules/{ns}/{name}/        模块级数据（如分包缓存）
      shared/{name}/                    插件间共享数据（可选）
    data/
      lock/plugin-lock.json
      lock/pipeline-{hash}.json

## 内容条目：隐藏规则（`.` 前缀）

`content/` 里 **名字以 `.` 开头的目录 / 文件是保留条目**：不展示、不导出、
不计入。口径由 `VFS._candidates` 唯一定义，以下入口全部一致：

| 入口 | 行为 |
|---|---|
| `VFS.list` / `VFS.iter_scan` / `VFS.count_children` | 跳过隐藏条目与 `_index.md` |
| `VFS.count`（CLI「X 目录、Y 篇章节」） | 递归走 `_candidates`：隐藏目录不进、不计 |
| `Library.collect`（导出 / 整库统计） | 路径任一段以 `.` 开头 → 跳过 |
| 搜索标题索引 | 跳过隐藏目录 / 文件（`Library._ensure_title_index`） |

因此「阅读器看不见、导出却包含」不会发生；反之，**不要把隐藏目录当作
插件的数据容器** —— 缓存一律走 URI（见 `assets/local/{sources,plugins,modules}/...`）。

## 模块执行上下文：core 视图 / 插件视图

`ModuleContext` 是内置模块（`builtin:*`）的**完整视图**：含 `vfs` / `http` /
`lock_dir` / `out_dir` 等 core 层对象。插件模块（`manifest.namespace !=
builtin`）执行时经 `run_steps` 收到 **`PluginContext` 收窄门面**，只暴露：

    reader / constants / save_image
    progress / retry / log
    params / work_dir / source_ns / source_name

`ctx.reader` 即 `Facade`（见 [facade.md](facade.md)），是插件唯一的资源通道；
访问 `ctx.vfs` / `ctx.http` / `ctx.lock_dir` / `ctx.out_dir` → `AttributeError`。
即「插件只用公开 API」从约定变成执行层面的边界。**这是防误用，不是安全边界** ——
进程内插件仍可 `import lectora` 绕过。

## url-bases 的语义约束

`base` 列表的每一项都是**目录前缀**——Runner 无条件做 `base.rstrip("/") + "/" + rel`。

要引用某个**完整文件**，应使用 `get` authority（如 `get://assets/cache/abc.png`），**不要**塞进 `url-bases` 的 base 列表。

## 代码位置

| 组件 | 文件 |
|---|---|
| 公开 API（Facade / 子域 / FacadeError） | `src/lectora/facade/` |
| Parser / Registry / Runner / parse_resource / AssetRef | `src/lectora/components/resource/uri.py` |
| 内置 Runner（get / read / open / json / url-bases） | `src/lectora/components/resource/runners.py` |
| AssetStore（origin 分派 + 下载 + 缓存 + Markdown 渲染） | `src/lectora/components/resource/asset.py` |
| links | `src/lectora/components/resource/links.py` |
| JsonFile | `src/lectora/utils/json_file.py` |
| SecurityManager / TokenInfo | `src/lectora/components/security/manager.py` |
| 归一化策略 | `plugins/lgqm.halu.lu/modules/pick_content.py` |
| Web 代理端点 | `src/lectora/webview/routes.py::/api/internal` |
| CLI 身份（`CliComponent`） | `src/lectora/components/cli/component.py::CliComponent` |