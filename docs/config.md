# 配置规范

## 优先级

```
-cKEY=VALUE  >  --config FILE  >  data/config.json  >  内置默认
                ↑ 存在时忽略 data/config.json
```

`--config FILE` 是**显式指定**，语义上**完全替代**默认路径；
不叠加、不回落到 `data/config.json`。

## JSON 结构

`data/config.json` 与 `--config FILE` 共用同一格式：

```json
{
  "content": "content",
  "assets": "assets",
  "sources": ["data/sources.json"],
  "export-config": ["data/exports.json"],
  "plugins": "plugins",
  "overrides": "data/overrides",

  "plugin": {
    "enabled": true,
    "trusted": false,
    "strict": false
  },

  "log": {
    "level": "INFO",
    "file": null
  },

  "server": {
    "host": "127.0.0.1",
    "port": 8000,
    "auth": {
      "cookie-days": 30,
      "groups": {
        "reader": {
          "label": "阅读正文与目录",
          "permission": ["get://content/**", "library://content/**"],
          "type": "required"
        },
        "assets": {
          "label": "读取图片等资源",
          "permission": ["get://assets/**", "url-bases://assets/**"],
          "type": "default"
        },
        "export": {
          "label": "创建并查询导出任务",
          "permission": ["get://task/new/export/**",
                         "get://task/item/export/**"],
          "type": "optional"
        }
      }
    }
  },

  "export": {
    "warm-images": true
  },

  "tasks": {
    "dir": "tasks",
    "task-ttl": 1800,
    "max-tasks": 200,
    "stale-after": 3600,
    "log-limit": 200,
    "product-ttl": 86400,
    "web-product-ttl": 7200,
    "product-max-size": 2147483648,
    "orphan-grace": 3600,
    "sweep-interval": 600
  }
}
```

`-c` 的 key 与嵌套路径**一一对应**（只按 `.` 拆分）：

| 嵌套 key | `-c` 写法 |
|---|---|
| `plugin.enabled` | `-cplugin.enabled=…` |
| `log.level` | `-clog.level=…` |
| `server.auth.token-max-ttl` | `-cserver.auth.token-max-ttl=…` |
| `server.auth.groups` | `-cserver.auth.groups=…`（值 = JSON 文本） |
| `export.warm-images` | `-cexport.warm-images=…` |
| `tasks.product-ttl` | `-ctasks.product-ttl=…` |

- **没有 kebab 别名**：`-clog-level=…` 不等于 `log.level`，会报「未知的 -c 键」并给出就近建议；
- 顶层 key 本身含 `-` 的原样保留（`-cexport-config=…`）；
- 引导键（**`-D` 专用**，`-c` 不接受）：`-Droot=PATH`（项目根）、`-Ddata=PATH`（data 目录，含 config.json）、`-Dtype.mode=…`、`-Dtype.strict=…`、`-Dconfig.fail-fast=…`（配置问题汇总后报错退出）。
- **Windows PowerShell 断词**：`-Dtype.mode=trace` 会被 PowerShell 拆成 `-Dtype` + `.mode=trace` 两个参数，CLI 两种形态都收（`-c` 同理）。

## 完整字段表

见 `src/core/config/fields.py` 的 `FIELDS`（唯一来源）。引导键（`root` / `data` /
`type.mode` / `type.strict` / `config.fail-fast`）不在表里：它们只由 `-D` 传，
写进 `config.json` 不生效（会被当未知键告警）。

| KEY | 类型 | 默认 | 说明 |
|---|---|---|---|
| `content` | path | `content` | 章节库根目录 |
| `assets` | path | `assets` | 资源缓存根目录 |
| `sources` | path_list | `data/sources.json` | 数据源配置文件 |
| `export-config` | path_list | `data/exports.json` | 导出格式配置 |
| `plugins` | path | `plugins` | 插件目录 |
| `overrides` | path | `data/overrides` | 覆盖表目录（`*.json` 合并；source / export / pipeline） |
| `plugin.enabled` | bool | `true` | 是否加载插件 |
| `plugin.trusted` | bool | `false` | 跳过信任询问 |
| `plugin.strict` | bool | `false` | 加载失败是否终止 |
| `sandbox.enabled` | bool | `true` | 插件代码在受限沙箱里执行（关掉即回到全权限导入） |
| `sandbox.proxied` | json | 内置纯计算清单 | 沙箱可导入的模块树；插件在 `sandbox.requires` 里申请的树按并集合并进来 |
| `log.level` | str | `INFO` | 日志级别（支持分模块） |
| `log.file` | path_opt | `null` | 额外写入日志文件 |
| `log.stream` | str | `stdout` | 日志/进度条输出流（`stdout` / `stderr`） |
| `server.host` | str | `127.0.0.1` | browse 监听地址 |
| `server.port` | int | `8000` | browse 监听端口 |
| `server.auth.cookie-days` | int | `30` | 网页授权 cookie 有效天数（`0` = 会话级）；`token-max-ttl` 生效时改由它决定 cookie 存活 |
| `server.auth.token-ttl` | int | `3600` | browse token **单次**有效期（秒）：页面会自动续期；`0` = 不过期 |
| `server.auth.token-max-ttl` | int | `2592000` | token 续期的**绝对上限**（自签发起算的秒数）；`0` = 不限制 |
| `server.auth.groups` | json | 内置 5 组 | 网页可申请的权限组（配置后**整体覆盖**内置默认） |
| `server.auth.asking-code.length` | int | `6` | 授权人工核对码位数：`0` = 不使用（退回 y/N），正数 = N 位数字；**负数非法**，上限 `64`（超出即拒绝：位数要人工手敲，且前端会按位数分配内存） |
| `server.auth.asking-code.shown-in-console` | bool | `true` | 是否把核对码打印到服务端控制台（浏览器窗口**始终**显示） |
| `server.debug.enabled` | bool | `false` | 启用 `/debug` 调试控制台（浏览器内执行受限 Python）；关闭时整棵 `/debug` 一律 404 |
| `server.debug.session-ttl` | int | `1800` | 调试会话空闲回收秒数；`0` = 不回收 |
| `server.debug.max-sessions` | int | `8` | 同时保留的调试会话上限；超限淘汰最久未用者 |
| `server.debug.max-output` | int | `20000` | 单次执行回显的字符上限；`0` = 不截断 |
| `server.debug.exec-timeout` | float | `10` | 单条命令的执行超时（秒）；`0` = 不限制 |
| `server.debug.proxied` | json | `{}` | `src` 代理的可达名单（属性树：值是子树，或名称来源属性名（如 `__all__`），或名称数组） |
| `export.warm-images` | bool | `true` | 导出时预热图片 |
| `tasks.dir` | path | `tasks` | 任务工作/产物根目录（`temp/` 与 `product/` 两区） |
| `tasks.task-ttl` | float | `1800` | 无产物结束态任务在内存表保留秒数；`0` = 不自动回收 |
| `tasks.max-tasks` | int | `200` | 无产物结束态任务表容量；`0` = 不限 |
| `tasks.stale-after` | float | `3600` | 运行中任务无心跳判僵尸秒数；`0` = 不判 |
| `tasks.log-limit` | int | `200` | 每任务保留日志条数；`0` = 不保留 |
| `tasks.product-ttl` | float | `86400` | 普通任务产物保留秒数；`0` = 不自动过期 |
| `tasks.web-product-ttl` | float | `7200` | 网页导出产物保留秒数；`0` = 不自动过期 |
| `tasks.product-max-size` | int | `2147483648` | 产物总量上限（字节）；`0` = 不限 |
| `tasks.orphan-grace` | float | `3600` | 无索引归属的产物目录宽限秒数 |
| `tasks.sweep-interval` | float | `600` | 后台清理周期秒数；`0` = 不启动后台清理 |
| `type.mode` | str | `productive` | 类型安全模式：`trace` / `debug` / `productive` / `optimized`（见下） |
| `type.strict` | bool | `false` | 边界校验失败是否抛错（默认仅记录告警） |

### 任务产物生命周期（tasks.*）

- 任务元数据落盘 `tasks/index.json`，进程重启后已结束任务仍可查询、下载产物；
  半成品（重启时的 running / pending）会被清理，不进入索引。
- 普通产物按 `tasks.product-ttl` 保留；网页导出按更短的
  `tasks.web-product-ttl`，每次下载/读取产物都会刷新活跃时间，长期不访问才回收。
- 产物总量超过 `tasks.product-max-size` 时，按完成时间从旧到新淘汰。
- 索引里没有归属的 `product` 目录（历史残留）在 mtime 超过
  `max(product-ttl, orphan-grace)` 后清理，刚创建的目录受宽限期保护。
- `tasks.sweep-interval` 控制后台清理周期；`0` 只关闭后台线程，服务启动与
  CLI 导出前仍会强制扫描一次。
- TTL / 体积为 `0` 表示关闭对应限制；`max-tasks` / `log-limit` 为 `0`
  分别表示不限、不保留日志。

## Field 元数据与校验

`FIELDS` 的每个叶子是一个 `Field`，它同时是**默认值、类型转换、取值约束与说明**的来源：

| 属性 | 作用 |
|---|---|
| `type` | `ConfigType` 适配器实例：负责原始值 → Python 值。`IntType` / `FloatType` 可带 `min` / `max`（闭区间）与 `strict`（`False` 时越界钳到边界，用于「负数没意义、归零即可」的字段） |
| `default` | 缺省值；配置文件里没写就用它 |
| `description` | `--help` 键表与本文档字段表里的说明 |
| `validator` | 特异性处理（权限组归一、`type.mode` 枚举等）；入参是适配后的值，返回替换值，非法抛 `ConfigAdaptFallback` |

- 字段 id = 它在 `FIELDS` 里的路径（`".".join(path)`），`Field` 上不重复携带名称；
- **结构与取值都只告警、不中断**：未知键、段写成标量、值形态不对，一律记 WARNING（logger `reader.config`）后回落，并写明「这是回落」；`-Dconfig.fail-fast=true` 时改为汇总后一次报错退出；
- 键树只有 `FIELDS` 一份：未知键按路径逐层判定（`log.lvl` 也算），并给就近建议。

### 配置诊断（结构与取值）

`config.json` 的键树只有 `FIELDS` 一份真值，诊断分两层，**都只告警不中断**：

| 命中 | 表现 | 后果 |
|---|---|---|
| 未知键（任意层级，含 `log.lvl`） | WARNING + 就近建议 | 该键忽略 |
| 段写成标量（`"log": "x"`） | WARNING | 该段忽略，其下字段回落默认 |
| 值形态不对（`"content": 123`、`"plugin": {"enabled": "true"}`） | WARNING | 该字段回落（适配器给的替代值优先，否则 `default`） |

- JSON 与命令行两条通道分开：配置文件里布尔就该是布尔、`int` 不收 `true`；`-c` / `-D` 的文本由适配器宽松解析（`"true"` / `"YES"` / `"on"` 都认）。
- `-Dconfig.fail-fast=true` 时，以上问题**汇总后一次报错退出**。

### 配置快照 config.snapshot

`AppConfig` 有四样东西：引导字段 `project_root` / `data_dir`，**配置快照**
`snapshot`，以及配置诊断 `problems`。快照按 id 层级访问，段名里的 `-` 换成 `_`：

```python
config.snapshot.server.auth.token_ttl      # server.auth.token-ttl
config.snapshot.tasks.product_ttl          # tasks.product-ttl
config.snapshot.export_config              # export-config
config.snapshot.export.warm_images         # export.warm-images
```

- 快照是配置值的**唯一存储**；
- 运行时是 `types.SimpleNamespace`；静态类型在 `src/core/config/snapshot.pyi`，
  由 `tools/gen_snapshot_stub.py` 从 `FIELDS` 生成（生成物入库，勿手改）；
- 数据源 / 导出格式的加载与缓存属于运行期环境（`AppContext.sources()` /
  `formats()` / `find_format()`），不在 `AppConfig` 上。

## 数据源 / 导出格式的命名（ns:bare）

`data/sources.json` 与 `data/exports.json` 的 `name`、以及 pipeline 里的
`module` 引用，用**同一套命名**（`src/core/identifier.py` 的 `Identifier`）：

- 本地配置默认命名空间 `builtin`：写 `{"name": "builtin:txt"}`、
  `{"module": "builtin:txt-render"}`；**裸名等价**（`"txt"` / `"txt-render"`），
  读入时统一补成 `builtin:`；
- 插件配置默认命名空间是插件名：裸名补成 `<插件>:…`；
- `-f FORMAT` 与 `--override NAME$…` 按标识比较，`txt` 与 `builtin:txt`
  指同一个格式；
- 模块支持的选项以模块 manifest 为唯一权威：
  `get://contribution/all/info/module/<ns>/<id>` 给出 `user_params` /
  `params_schema`（`enum` = 闭合取值，`examples` = 建议值），导出面板按它显示选项。

### 并行策略（复合 Bundle 怎么吃）

一个模块可能拿到多个 Bundle（组）：前一步的 `run` 返回 `BundleGroup` 时，
pipeline 按**本步模块声明的策略**分派。能力视图给出 `parallel_mode` /
`parallel_workers` / `parallel_exclusive`：

| 字段 | 缺省 | 说明 |
|---|---|---|
| `mode` | `serial` | `raw` = 整组原样交给模块自行处理；`serial` = 逐元素串行各调一次；`parallel` = 逐元素并行各调一次 |
| `workers` | `4` | 组内并发上限；`0` = 不限（此时只受调用方 `-j` 约束；两者都给时取小） |
| `exclusive` | `false` | 严格全局串行：该模块不与任何其它执行重叠（源级调度据此判定整条管线能否并发，且不允许 `parallel` 分派） |

- `serial` / `parallel` 分派保原始顺序：分支返回单个 Bundle 顶替原位、返回
  `None` 丢弃该分支、返回 `BundleGroup` 原地展开；分派后组为空即报错。
- 步骤参数 `params.parallel` 可整块覆盖 `mode` / `workers` / `exclusive`
  （与 `retry` 同一套覆盖语义）。
- 管线必须以 `builtin:done` 结尾：结束时是组或 `None` 都算未终止，直接报错。

内置 TXT 渲染只有一个模块：

| 模块 | 输出 |
|---|---|
| `builtin:txt-render` | 结构化纯文本：列表保留标记、表格转单元格制表符、脚注在文末成「注：」区 |

## 覆盖表（高级用户）

`data/overrides/`（字段 `overrides`）下的**全部 `*.json`** 按文件名字典序合并为
一张规则表；每条规则 = 选择器（匹配谁）+ 动作（改什么）。**规则只能修改
pipeline 内容**（模块名与模块参数），源与格式的其它字段不接受覆盖。

三类目标（`category`）：

| category | 目标 | 名字（`NAME`） |
|---|---|---|
| `source` | `data/sources.json` + 插件源 | 源名（`ns:bare` / 裸名） |
| `export` | 导出格式 | 格式名（如 `builtin:docx`） |
| `pipeline` | 占位符流水线（`data/lock/pipeline-<hash>.json`） | `<hash>`（支持 `pipeline/*`） |

字符串与对象两种写法（等价），完整示例：

```json
[
  "source/lgqm.huijiwiki.com:huijiwiki@builtin:scan-html$retry.max_times=100",
  "source/lgqm.halu.lu:lzjluzijie,lgqm.halu.lu:sc@builtin:get-repo$retry.delay=3.0",
  "pipeline/f26e1f1d7726980e$retry.max_times=100",
  {"selector": {"category": "source", "module": "builtin:get-repo"},
   "path": "strategy", "value": "tarball"},
  {"selector": {"category": "source", "identifier": "sudugu:*",
                "module": "sudugu:get-txt"},
   "path": "min_interval", "value": 2.5},
  {"selector": {"category": "source",
                "identifier": ["lgqm.halu.lu:*", "sudugu:*"],
                "module": ["builtin:get-repo", "builtin:scan-html"]},
   "path": "retry.max_times", "value": 100},
  {"selector": {"category": "source", "identifier": "lgqm.huijiwiki.com:huijiwiki",
                "module": "builtin:process-html"},
   "replace": {"name": "builtin:process-html", "params": {"split_on": "h3"}}},
  {"selector": {"category": "export", "identifier": "builtin:txt",
                "module": "builtin:txt-render"},
   "replace": {"name": "builtin:txt-render", "params": {"encoding": "gb18030"}}}
]
```

- 前三条是字符串形态：单目标 + 指定模块、逗号多目标、占位符流水线（按 hash）；
- 第 4、5 条按模块 / 命名空间圈定范围（第 4 条不写 `identifier` = 所有源）；
- 第 6 条演示数组 selector（`identifier` / `module` 都可给列表）；
- 最后两条是 `replace`：源侧换模块参数，导出格式把 `txt-render` 换成 legacy。

- **字符串**：`[category/]NAME[,NAME...][@M1,M2]$PATH=VALUE`
  - `$` 之后是**相对 `params`** 的 dot 路径（支持数字索引，如 `a.0.b`）；
  - `@M1,M2` 指定模块（全数字 = pipeline 索引；省略 = 该目标的所有模块）；
  - `category/` 前缀、`NAME` 与 `@MODS` 三处都支持**逗号列表**；`$PATH` 内不拆逗号。
- **对象**：`{"selector": 字符串或对象, "path": "…", "value": …}`
  - selector 对象只认 `category` / `identifier` / `module`（字段可为字符串或数组）；
  - `path` **相对 `params`**（不要再写 `params.` 前缀）；
  - 或改用 `replace`（与 `path`/`value` 互斥）：`name` 覆盖 pipeline 项的
    `module`，`params` **整块替换**（不做深合并）。

**category 从哪来**：只有两处 —— 规则自己写（`category` 字段 / `category/`
前缀），或命令行按当下命令补（`--override`：`sources` → `source`、
`export` → `export`）。不按字段组合猜类别：文件形态没有上下文，**必须显式写**，
否则加载即报错。

**匹配（NAME 与 module 通用）**：`*` 任意 / `ns:*` 按空间 /
`*:bare` 同名跨空间（可多命中）/ `ns:bare` 精确 / 裸 `bare` 唯一匹配
（内置优先；多义即未命中并提示改用 `ns:bare`）。

**优先级**：命令行 `--override` > 覆盖表（`-cKEY=VALUE` 属配置体系，不参与）。
`--override` 与文件共用同一套 selector，类别可省（按命令上下文补：
`sources` → `source`，`export` → `export`）。

**错误口径**：文件语法错 / 路径越界（写了 `params.` 前缀）/ 非法 category →
立即报错（退出 1）；写错目标名或模块名只记 WARNING、不中断（同一告警进程内
只报一次）。

## data 与 assets 的分工

落盘位置按判据选，别凭手感：

| 目录 | 谁管理 | 性质 | 丢了会怎样 |
|---|---|---|---|
| `data/` | **只有主体**（本进程） | 明确的、重要的文件 | 丢了就是丢了（配置、贡献声明、信任表） |
| `assets/` | 缓存 / 插件 / 模块**多方** | 可能较大但非必须 | 删了可重建（缓存、中转、渲染产物） |

一句话：**用户意图放 `data`，运行期产物放 `assets`**。逐条落点见
`src/core/config/__init__.py` 模块 docstring 的目录表；插件自己的可写数据一律在
`data/plugins/<ns>/` 下（`config.json` + `contributions.json`）。

内容侧的一条相关口径：`content/<卷>/` 若**只有子目录、自己没有 `_index.md`**
（例如 `Sudugu/` 下直接摆书），读取时按**空卷**处理（标题取目录名、不落盘）
—— 目录本身就是节点，`_index.md` 只是它的元数据。`exist()` 仍只认物理节点，
所以索引会在真正写入时被补上（`write_index_if_missing`）。

## 插件声明（plugin.json，api_version 2）

插件的贡献项统一写在 `provides` 块里：**类别 → 声明**，由一张类别表驱动解析与
登记（新增类别只加一行，见 `src/plugin/kinds.py`）。

| 类别 | 形态 | 说明 |
|---|---|---|
| `modules` | 对象：`标识 → "pkg.mod:ATTR"` | pipeline 模块 |
| `bundles` | 对象：`kind → "pkg.mod:ATTR"` | bundle 类型 |
| `sources` | 数组：文件相对路径 | 数据源（文件内一条 = 一个源） |
| `formats` | 数组：文件相对路径 | 导出格式 |

每一项都接受**简写**与**展开式**（展开式可带 `description`，将来类别可加自定义键）：

```json
{
  "id": "sudugu",
  "name": "速读谷",
  "version": "2.0.0",
  "api_version": 2,
  "description": "……",
  "user_params": ["base_url"],
  "provides": {
    "modules": {
      "get-book": "modules.book:GET_BOOK",
      "get-txt": {"ref": "modules.txt:GET_TXT", "description": "整本 TXT 分包抓取"}
    },
    "sources": ["sources.json"]
  }
}
```

顶层**只放元数据**（`name` / `version` / `api_version` / `description` /
`author` / `python` / `enabled` / `priority`）与 `user_params`。旧的顶层字段
（`modules` / `bundles` / `sources` / `export_configs`）在 v2 下**直接报错**并给出
迁移写法、不做静默兼容 —— 键校验走的是「已知键宽容」（未知键放行），静默忽略会
让「声明了却完全没生效」极难排查。

解析**不加载插件代码**：`plugins list / info / check` 与后续的 `scripts list`
都只看声明。

## 插件沙箱（sandbox）

插件内**全部 Python 代码**（`scripts`、`modules`、辅助模块）默认在沙箱里执行：
源码先过 RestrictedPython 编译（属性读写改写为 `_getattr_` / `_write_`），执行时
用受限内建，`import` 由 `sandbox.proxied` 的模块树决定。

- `sandbox.enabled`（默认 `true`）是**用户**的开关；插件不能关，只能申请。
- `sandbox.proxied` 的写法与 `server.debug.proxied` 同形，但语义是模块
  可达性：

  ```json
  "sandbox": {
    "enabled": true,
    "proxied": {
      "math": ["sqrt", "pi"],
      "urllib": {"parse": ["urlparse", "quote"]},
      "src": {"core": {"types": "__safe__"}}
    }
  }
  ```

  对象 = 只放下列子模块；数组 = 逐个名字放行；字符串（`"__safe__"`）= 读模块
  自带的同名名字表（宿主 API 用）。标准库模块没有 `__safe__`，名字直接写数组。
  **没有「整模块放行」这种写法**：模块命名空间里挂着它自己 `import` 进来的模块
  （`calendar.sys`、`json.codecs`），整模块放行等于把内部依赖一起交出去；运行期
  还会再把「值是模块对象」的名字过滤一遍。默认清单在
  `src/sandbox/defaults.py`（纯计算标准库 + 宿主 API 的安全子集）。

- **宿主 API 用模块级 `__safe__` 声明，不用 `__all__`**：`src.core.config.__all__`
  里混着 `read_json` / `write_json_atomic`（任意路径读写）、`AppConfig`（读配置），
  按 `__all__` 放行等于把文件系统一起交出去。`__safe__` 只列「本身不提供越权
  能力」的名字；新增导出时顺手维护它（`@src.sandbox.safe` 也可给单个对象打标）。
- 插件需要名单外的模块（`socket`、`pathlib`、第三方 `yaml`…）时，在自己的
  `plugin.json` 里申请，写法与 `proxied` 同形：

  ```json
  "sandbox": {"requires": {"socket": ["AF_INET", "create_connection"],
                           "urllib": {"request": ["Request", "urlopen"]}}}
  ```

  `requires` 与 `proxied` 按**树并集**合并：子树递归、名字数组合并；两份来源
  写法对不上（名称来源不同、子树 vs 名字数组）直接报错，不猜、不放宽。插件多
  带来的名字会在信任确认里列为「名单变化」。插件只能申请，不能写 `enabled`。
  `src.*` 只能申请默认名单里**已经存在**的节点，不能新增子树或名字——宿主 API
  不是插件可以扩张的接口。`requires` 参与内容指纹，改动会触发重新信任。
- **交互面下发的是受限对象，不是宿主机路径**：目录载荷（`builtin:directories`
  的 `Bundle.data`）与 `ctx.temp_dir` 在插件侧一律是 `PathJail`——只能在授权根内
  读写，`str` / `repr` 只给根内相对路径，不实现 `__fspath__`；真实路径存在模块级
  注册表里（弱引用键控），对象自身没有承载它的槽位。assets 返回的句柄包成
  `SafeHandle`（无 `.name`），`JsonFile` 不再暴露 `path`。宿主侧用
  `src.core.pathjail.real_path()` 取回真实路径，内建模块产出目录时自行包成
  `PathJail`；插件自建的目录可以在 `Bundle.data` 里传 `str` / `Path`，由管线边界
  统一包装后再下发。越界由 `path-jail` 与解析后包含性校验两道把关。
- **这不是安全边界**：沙箱收窄的是「能导入哪些模块、能拿到什么对象」，名单里的
  模块本身是真实对象——放行 `os` / `sys` / `socket` 就等于把对应能力完整交出，
  无法阻止恶意代码（详见 `docs/plugin_sandbox_audit.md`）。是否信任插件、是否
  放宽名单，由用户自行判断。
- 运行期硬拦截（与名单无关）：`__class__`、`__bases__`、`__subclasses__`、
  `__globals__`、`__builtins__`、`__code__`、`__dict__`、`gi_frame`、`f_globals`
  等能摸回真实命名空间的属性一律 `AttributeError`；`getattr` / `setattr` /
  `delattr` 同步包装。标准库模块本身仍是真实对象（不给标准库套受限编译），
  边界体现在「能不能拿到这个模块」与「拿到后能不能顺着对象图爬出去」。
- 逃生阀：`-csandbox.enabled=false` 回到旧的全权限导入；`plugin.strict`
  决定沙箱拒绝是终止还是跳过该插件。

## 本地贡献覆盖层（contributions.json）

脚本 / 用户追加的**数据型**贡献写在
`data/plugins/<ns>/contributions.json`，与插件目录里的声明互不相干：

- 落 `data/`（不是 `assets/`）的依据是**谁管理、能不能重建**：`assets` 是缓存 /
  插件 / 模块多方管理的可重建资源，而「我要追加速读谷的第 3 本书」是用户意图，
  不可重建 —— 属于 `data`（主体管理的明确文件，见 `core/config.py` 的目录表）；
- 插件目录是**代码**、参与信任指纹（`compute_hash`），写它会让每次操作都要求
  重新确认信任；覆盖层落在插件自己的数据目录里，插件自带声明因此保持只读；
- 同一标识**覆盖**插件自带的同名贡献（用户本地决定优先）；
- 只放行数据型类别（`sources` / `formats`）。出现 `modules` / `bundles` 或脚本
  一律报错 —— 覆盖层是数据文件，绝不允许注入可执行引用；
- 解析失败按插件加载失败处理，**不**静默忽略（否则表现为「我加的那本书不见了」）。

取值是**内联条目数组**（不是 `provides` 那样的文件路径数组）；键与换算口径与
`provides` 共用：

```json
{
  "sources": [
    {
      "name": "sudugu-51",
      "description": "速读谷：某书",
      "path": "Sudugu/某书/",
      "pipeline": [
        {"module": "sudugu:get-book", "params": {"book_id": "51"}}
      ]
    }
  ]
}
```

写入**必须显式授权**：它是一次 URI 操作，不是「上下文里的一个特权方法」——

```
get://contribution/<static|dynamic>/<verb>/<kind>/<ns>/<bare>
```

| 层 | 动作 | 说明 |
|---|---|---|
| `all` | `list` / `info` | 静态 + 动态**合并读**（同 id 动态层覆盖） |
| `static` | `list` / `info` | 内置 + 插件声明，**只读** |
| `dynamic` | `list` / `info` / `new` / `remove` | 本文件（`data/plugins/<ns>/contributions.json`），可增删 |

- 身份是 `ns` / `bare` **两段**，视图里给 `id = "ns:bare"`；`list` 可省 `<ns>`（按
  命名空间过滤，动态层不带则枚举所有插件）；
- `new` 载荷在 query：`data=<条目 JSON 文本>`（`Facade.contributions.add` 收对象，
  由它序列化）与可选 `description=`（条目自己没有描述时补上）；
- 例：`get://contribution/static/info/module/builtin/update-library`、
  `get://contribution/dynamic/new/source/sudugu/sudugu-123?data=…`；
- **鉴权在 `UriRegistry.resolve`**：`get://contribution/...` **不在任何默认权限集
  里**，必须由调用方显式声明。脚本在 `provides.scripts.<名>.uri_permissions` 里写，
  例如 `get://contribution/dynamic/new/source/{ns}/*`；
- 第二道约束（纵深防御）：只放行数据型类别；调用者的 token 前缀若是
  `script/<ns>`，则只能写自己命名空间 —— 数据会被当配置执行，写错命名空间后果
  不对称；
- `ctx.contribute(kind, ident, data)` 是这条 URI 的**薄包装**（没有第二条写路径）：
  权限不够会直接报错并提示该声明的权限。

「脚本能改什么」因此可以从它声明的权限里读出来，并随 token 一起吊销。这层是
**授权收敛 + 可审计**；进程内隔离由上一节的 `sandbox` 负责。

## 插件配置（plugins config）

每插件一份 `data/plugins/<ns>/config.json`（顶层对象，键值自定；旧布局
`data/plugins/<ns>.json` 首次读取时自动搬迁）：

```
main.py plugins list                       # 列出全部插件
main.py plugins info [NAME…]               # 插件详情（省略 = 全部）
main.py plugins check [NAME…]              # 依赖检查（退出码 5 = 有缺失）
main.py plugins trust NAME…                # 信任（写 data/lock/plugin-lock.json）
main.py plugins untrust NAME…              # 取消信任
main.py plugins config [list]              # 列出各插件已配置的键
main.py plugins config get NS [KEY]        # 读整份 / 某个 dot 键
main.py plugins config set NS KEY=VALUE    # 写（值按标量解析：true/整数/浮点/串）
main.py plugins config unset NS KEY        # 删（dot 键）
```

插件侧**只读**读取：模块里用 `ctx.settings`（`dict`，无配置时为空 dict）。
插件可在 `plugin.json` 里**可选**声明 `user_params`（建议的可配置键）；
`config set` 遇到未声明的键只提示、不阻塞。

**本次运行临时覆盖**（不落盘）：`-cplugin:<ns>:<key>=<value>`，键支持点分路径：

```bash
python main.py -cplugin:sudugu:min_interval=2.5 scripts run sudugu:add-book 51
python main.py -cplugin:sudugu:http.timeout=5 sources update …
```

- 优先级：`-cplugin:`（本次运行）> `data/plugins/<ns>/config.json` > 缺省；
- 只影响插件读到的 `ctx.settings`；`plugins config get/list/set/unset` 读写的**始终是
  文件本身**（否则一次临时覆盖会被 `set` 固化进盘）；
- 与核心配置键不冲突：`plugin.enabled` / `plugin.trusted` 是 `plugin.`（点）前缀，
  仍走 `-c`；`plugin:`（冒号）只用于插件配置覆盖；
- 形态不合法 → 打印用法并退出 2（不会静默落到核心配置里）。

CLI 的贡献 / token / 任务管理见 [`cli.md`](cli.md)。

分工：**覆盖表改 pipeline 内容**（模块参数，三类目标都覆盖）；
**插件配置放插件自定设置**，由插件自己读。占位符流水线没有源身份，
按源调整其行为请用 `category=pipeline` 的覆盖表。

## 网页权限组（server.auth.groups）

浏览器（`browse`）授权按**权限组**发放，组定义写在 `config.json`：

```json
"server": {
  "auth": {
    "cookie-days": 30,
    "groups": {
      "reader": {
        "label": "阅读正文与目录",
        "permission": ["get://content/", "library://content/"],
        "type": "required"
      },
      "export": {
        "label": "创建并查询导出任务",
        "permission": ["get://task/new/export/**",
                       "get://task/item/export/**"],
        "type": "optional"
      },
      "load": {
        "label": "查询占位符章节的加载状态",
        "permission": ["get://task/item/placeholder/**"],
        "type": "default"
      }
    }
  }
}
```

- `label`：控制台询问与前端勾选框显示的名字；
- `permission`：gitignore 风格**通配符**列表（`*` 不跨 `/`、`**` 跨、
  `?` 单字符）；请求 URI 与模式**整串匹配**——没有隐式"目录/前缀"覆盖，
  要覆盖某目录下全部内容必须显式写 `/**`（内置默认组都是这种写法）；
  - **否定权限**：以 `!` 开头表示拒绝，如
    `["get://content/**", "!get://content/secret/**"]` = 除 secret 外全给。
    判定**先否定、后允许**（否定优先），既未命中允许也未命中否定 → 默认拒绝；
  - 否定项只收紧权限：派生（`derive`）时正向项必须是父集合的子集，否定项
    任意写；父的否定会被子 token **继承**（不能借派生甩掉）；
- `type`：`required` 必选（任何授权都包含，前端锁定勾选框）/
  `default` 默认勾选 / `optional` 默认不勾；
- 不定义 `groups` → 使用内置默认组；定义了则**整体覆盖**（不合并）；
- 组名即前端提交的 id；未知组名一律丢弃（客户端不能自造通配符）；
- 内置默认组里有 **`manage`（授权管理，required）**：`get://security/tokens/*/@self`
  —— 查看 / 测试 / 撤销**自己**的 token（`@self` 天然锁死到调用者自身）。
  前端「授权管理」面板的「撤销授权」用的就是它；自定义 `groups` 时若想要这个能力，
  需要自己写一组 `"permission": ["get://security/tokens/*/@self"], "type": "required"`。

签发的 token 是 persistent：落盘 `data/lock/tokens.json`（只存 digest +
元数据，不含明文），cookie 带 `Max-Age`——服务端 / 浏览器重启后授权依然
有效。改权限组后重新申请即可获得新范围的 token。

前端「授权」面板里，每个权限组右侧有一枚**可用性标记**，由
`GET /api/auth/covers?permissions=…`（resolve `covers/@self`）判定——
当前 token 是否**逐条覆盖**该组的权限：`✓` 全覆盖 / `✗` 有缺口（含被否定
权限挡住）/ `—` 尚未授权（无 token）/ `?` 判定不可用（token 缺 `@self`
权限）。判定是保守的：证明不了覆盖即按 `✗` 处理。

### token 有效期与自动续期（server.auth.token-ttl / token-max-ttl）

签发的 browse token 是**短有效期 + 可续期**：页面打开期间自己延长授权，
用户不必重新申请。两个键分别约束"单次活多久"与"最长能活多久"：

```json
"server": {
  "auth": {
    "cookie-days": 30,
    "token-ttl": 3600,
    "token-max-ttl": 2592000
  }
}
```

- `token-ttl`：**单次**有效期（秒）。每次续期是"从现在起再活这么久"的
  滑动窗口，且**永不缩短**原有的有效期；`0` = 不过期（此时不签发续期
  策略，页面也不需要续）。
- `token-max-ttl`：续期的**绝对上限**（自签发起算的秒数）。到点后一律
  拒绝续期，只能重新申请；`0` = 不限制。
- 续期策略随 token 一起下发（`renew` 元数据：是否可续 / 单次时长 /
  绝对上限），默认关闭——**只有显式授予的 token 能续**，ROOT 与未授予
  的一律拒绝。
- **cookie 存活与绝对上限对齐**：`Max-Age` 取 `token-max-ttl`；它为 `0`
  时退回 `cookie-days`；两者都为 `0` 则不带 `Max-Age`（会话级）。这样
  cookie 不会先于 token 失效而把自动续期链路掐断。
- 控制台在申请授权时会打印有效期、会自动续期与最长期限；授权面板显示
  当前续期状态，并提供「立即续期」按钮。

### 人工核对码（server.auth.asking-code）

申请授权时浏览器窗口会显示一串数字（核对码），终端要求**手敲同一个号码**
才放行（错即拒绝）——它只用于**人工比对**，防止误批准别的窗口 / 客户端的
申请，不是密钥、不是鉴权因子：

```json
"server": {
  "auth": {
    "asking-code": {
      "length": 6,
      "shown-in-console": true
    }
  }
}
```

- `length`：核对码位数。`0` = 不使用核对码（退回 `y/N` 确认）；正数 = N 位
  数字；**负数非法**（AppConfig 构造期即报错）；
- `shown-in-console`：是否把核对码打印到服务端控制台。浏览器窗口**始终**
  显示核对码；关掉控制台打印意味着你必须看着浏览器窗口把号码敲进终端。

## 调试控制台（server.debug）

`/debug` 是独立页面（不进主 SPA），在浏览器里对**当前进程**执行受限 Python：

```json
"server": {
  "debug": {
    "enabled": true,
    "session-ttl": 1800,
    "max-sessions": 8,
    "max-output": 20000
  }
}
```

- 默认关闭；关闭时 `/debug` 与普通未知路径一样 404，不暴露端点存在性。开启后启动
  横幅打 WARNING，会话创建记 INFO，每条命令执行记 `webview.debug` 的 DEBUG
  （用 `-clog.level=webview.debug=DEBUG` 单独放大）。
- 只接受持有**有效浏览器 token** 的调用者。会话由服务端签发 `sessionId` 并绑定创建
  者的 token 摘要（续期不换串，摘要稳定）；换一个 token 携带同一 `sessionId` 一律按
  「会话不存在」处理，不泄露它是否被占用。
- 会话只活在进程内存里，重启即清空；空闲超过 `session-ttl` 秒回收，超过
  `max-sessions` 时淘汰最久未用者（连同其明文 token）。
- REPL 用 RestrictedPython，命名空间只有 `facade` / `webapi` / `ctx` /
  `get_ctx` / `help` / `src`，没有 `import` 与 `open`；`webapi` 以当前上下文的
  token 打本机 `/api/*`。`src` 只能走到 `server.debug.proxied` 里列出的节点。
- 可在页面上用明文 token 注册额外上下文，再用 `get_ctx("名称")` 取用（取用不改变
  当前上下文，`ctx` / `facade` / `webapi` 仍指向会话当前上下文）；token 只存服务端，
  响应与日志都不回显。
- `help()` 无参列出当前上下文、会话变量、注入对象与可用内建；`help(对象)` 给出
  类型、签名、完整文档，以及沙箱内可访问的成员——按类 / 方法 / 属性 / 可调用
  对象分组，下划线开头的一律不可用。
- 表达式的结果上方标出类型：模块 / 类 / 函数报自身标识（`<module 'src.core.app_context'>`、
  `<class 'src.resource.uri.Response'>`、`<function run>`），其余用类型限定名——
  内置类型用短名（`int`），其余带模块前缀（`src.resource.uri.ParsedURI`）；
  `help(对象)` 的类型行与属性列表用同一格式。
- `exec-timeout` 秒内没执行完就返回超时错误，不再继续等。超时点向执行线程注入
  中断异常，纯 Python 的循环（哪怕自己关了 `sys.settrace`）会被真正打断、线程随之
  结束；卡在 C 调用（大数组运算、系统调用）里的代码没有字节码可打断，命令会在后台
  跑完（daemon 线程，进程退出即消失）。`0` = 不限制。
- `proxied` 决定 `src` 能翻到哪些内部对象：每个节点给出一份「可用名字」，名字
  出现在名单里就解析成真实对象（模块 / 类 / 函数）。

  ```json
  "debug": {
    "enabled": true,
    "proxied": {
      "src": {
        "resource": {"uri": "__all__"},
        "webview": {"debug": {"repl": ["run", "new_globals"]}}
      }
    }
  }
  ```

  值有三种写法：**对象** = 继续下钻（键是属性名，值递归）；**字符串** = 从该对象
  的这个属性取名称数组（`"__all__"` 最常用）；**字符串数组** = 直接列名。上面这
  例子能点到 `src.resource.uri.Response`（`uri.__all__` 导出的名字）和
  `src.webview.debug.repl.run`。名字不在名单里直接报错并列出本层可用项；空对象
  不是合法节点。代理只读，赋值会报错；`repr`、类型行与 `help` 的类型/签名/文档
  都取真实对象并加 `(Proxied)` 前缀（`repr` 如 `(Proxied) <module 'src.resource'
  from '…'>`，类型如 `(Proxied) <module 'src.resource'>`）；成员列表与属性访问
  只认配置给出的名字。默认空名单：不配置就一个节点都点不开。
- `import` 走同一份名单，配置里的顶层键就是可导入的根：`import src.webview.debug`
  拿到的仍是 `src` 代理（之后的 `src.webview.debug` 逐层过名单），
  `from src.resource.uri import Response` 也只是对代理取一次受控属性。根不在表里
  （如未配置 `os` 时的 `import os`）直接报错并列出可导入的根；点名到终点后再往下
  （`uri` 已是终点时的 `import src.resource.uri.Response`）同样拒绝。要放开别的
  模块，把它加进 `proxied`，例如 `"re": ["compile", "match"]`。
- 暴露面靠默认关闭、本机访问、会话绑定、回显上限（`max-output`）、执行超时与
  代理名单（`proxied`）共同压缩。

## 类型安全模式（type.mode / type.strict）

reader 内置四级类型安全模式，由环境变量或命令行开关选择：

| 模式 | 含义 | 边界校验 | 内部运行时检查（typeguard hook） |
|---|---|---|---|
| `trace` | 排障最严 | 全开 | 全包 `src` + `ALL_ITEMS` + 记录并继续 |
| `debug` | 开发检查 | 全开 | 仅关键模块白名单 + `FIRST_ITEM` + 失败即抛 |
| `productive` | **默认** | 仅边界 `trycast` | 关闭 |
| `optimized` | 最高性能 | 关闭（纯透传） | 关闭 |

- **边界校验**：对 `sources.json` / `exports.json` / `plugin.json` /
  `trusted.json` / token 持久文件 / HTTP 入出口 JSON 等外部边界做「已知键宽容」
  校验——只查声明的已知键类型，**未知键放行、不重建数据**。失败默认只记
  `WARNING`（日志前缀 `[typecheck]`），不改变任何控制流。
- `config.json` **不走**这套契约校验：它的键树与形态由 `FIELDS` 驱动，诊断见
  「配置诊断（结构与取值）」一节，同样只告警。
- **内部运行时检查**：`trace` / `debug` 通过 typeguard import hook 对后续 `import`
  的 `src` 模块做注解检查。`trace` 记录并继续（适合排查噪声），`debug` 失败即抛。
- **热路径豁免**：逐章节渲染等热路径不逐项校验，仅整包 payload / 整个配置文件
  校验一次；章节响应等高频出口仅在 `trace` / `debug` 下校验。

### 模式来源（优先级：CLI > 环境变量 > 默认）

```bash
# 环境变量
export READER_TYPE_MODE=trace
export READER_TYPE_STRICT=true

# 命令行（-D 引导键，必须早于任何 src 子模块加载）
python main.py -Dtype.mode=trace browse
python main.py -Dtype.mode=debug -Dtype.strict=true browse
```

> 注意：`type.mode` 来自**配置文件**时，因 hook 已在 `src/__init__.py` 按
> env / CLI 安装完毕，无法追溯已导入的模块——此时内部运行时检查不会生效，
> 仅边界校验立即生效。请改用 `-Dtype.mode=` 或环境变量开启 `trace` / `debug`。

## 值解析

| 类型 | 解析规则 |
|---|---|
| `path` | 相对路径基于 `project_root`；`~` 展开；`resolve()` |
| `path_list` | 字符串按 `os.pathsep` 分隔；列表逐项解析 |
| `path_optional` | 空串 / null → `None`；否则同 `path` |
| `bool` | `true/false` / `1/0` / `yes/no` / `on/off`（不区分大小写） |
| `int` | `int(raw)` |
| `float` | `float(raw)` |
| `str` | `str(raw)` |

## 加载流程与进程入口

`Session` 是**进程唯一入口**：配置之外的一切（插件注册表、Library/VFS、
任务、安全存储、URI 注册表、日志）都在**首次访问**时创建，创建即登记进
收尾栈，`Session.close()` 逆序执行。

```
main(argv)
  ├── extract_reserved(argv)  → overrides / config_file / tail
  ├── AppConfig(root, overrides, config_file=…)
  │     ├── loader.load_config(cli_overrides, config_file, data_dir)
  │     └── loader.load_values(...) → snapshot.build_snapshot(...)
  ├── build_parser(config) / parse_args(argv)      # 只读文件，无需环境
  └── Session(config, args)
        ├── 日志（立即配置）                       # 收尾：flush + 移除 handler
        ├── registry / ctx / tasks / security / uri_registry   # 惰性
        └── session.close()                        # LIFO 逆序
```

**停机顺序**（`Session.close()`，逆序执行）：

1. 任务管理器：拒绝新任务 → 等在跑任务（默认 30s）→ 超时协作式取消 → 停清理线程；
2. 环境：丢弃 VFS / Library / 注册表引用，清 sources / formats 缓存；
3. 日志：flush 并摘掉 handler。

收尾**期间**资源仍可读（任务取消要用 security / tasks），全部跑完才置
「已收尾」；此后任何惰性属性都直接抛错，不会再悄悄重建资源（包括 ROOT 凭证）。

`load_config` 按「`data/config.json` → `--config` → `-c`」的顺序合并，再把合并
结果交给 `ALL_FIELDS` 逐项取值与校验，最后组装成 `config.snapshot`。

**分级由调用栈决定**：命令不声明"要哪一级环境"——`sources list` 只碰
`session.config` 与 `session.registry`，不会建 VFS、不会取 ROOT token；
`export` / `list` / `read` 走到 `session.ctx` 的那一刻才构建 Library 与 VFS。
`AppContext` 只是环境值对象（字段 + `sources()` / `formats()` 访问器），
不再有自己的 `current` / `install` / `reset`。

## 使用示例

```bash
# 命令行覆盖（最高优先级）
python main.py -cplugin.trusted=true sources update

# 指定配置文件（忽略 data/config.json）
python main.py --config my-config.json list

# 分模块日志
python main.py -clog.level=INFO,content.vfs=DEBUG sources update

# 文件日志
python main.py -clog.file=logs/debug.log sources update
```

## 依赖库

- `dotty-dict`：`.` 分隔的路径读写
- 自写 `_deep_merge`：递归 dict 合并（dotty-dict 的 update 是浅合并）