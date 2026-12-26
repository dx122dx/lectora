<!-- SPDX-License-Identifier: AGPL-3.0-only -->
<!-- SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com> -->
# 配置规范

## 优先级

```
-cKEY=VALUE  >  -Dconfig.file=FILE  >  data/config.json  >  内置默认
                  ↑ 存在时忽略 data/config.json
```

`-Dconfig.file=FILE` 是**显式指定**，语义上**完全替代**默认路径；
不叠加、不回落到 `data/config.json`。

## JSON 结构

`data/config.json` 与 `-Dconfig.file` 指定的文件共用同一格式：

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
        "task-view": {
          "label": "查看任务列表、详情与产物",
          "permission": ["get://task/list**", "get://task/types**",
                         "get://task/item/**"],
          "type": "default"
        },
        "task-manage": {
          "label": "取消与删除任务",
          "permission": ["get://task/cancel/**", "get://task/delete/**"],
          "type": "default"
        },
        "task-new-export": {
          "label": "创建导出任务",
          "permission": ["get://task/type/export/schema**",
                         "get://task/create/export**"],
          "type": "default"
        },
        "task-new-update": {
          "label": "创建数据源更新任务",
          "permission": ["get://task/type/update/schema**",
                         "get://task/create/update**",
                         "get://assets/**",
                         "get://content/**",
                         "open://assets/cache/**",
                         "json://assets/sources/**",
                         "open://assets/sources/**",
                         "json://assets/plugins/**",
                         "open://assets/plugins/**",
                         "json://assets/modules/**",
                         "open://assets/modules/**"],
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
| `export.warm-images` | `-cexport.warm-images=…` |
| `tasks.product-ttl` | `-ctasks.product-ttl=…` |

- **没有 kebab 别名**：`-clog-level=…` 不等于 `log.level`，会报「未知的 -c 键」并给出就近建议；
- 顶层 key 本身含 `-` 的原样保留（`-cexport-config=…`）；
- 引导键（**`-D` 专用**，不属于配置键）：见下节；
- **Windows PowerShell 断词**：`-Dconfig.file=x` 会被 PowerShell 拆成 `-Dconfig` + `.file=x` 两个参数，CLI 两种形态都收（`-c` 同理）。

### 引导键（`-D`）

声明在 `src/lectora/core/bootstrap/structure.py` 的 `BOOT_FIELDS`（唯一来源）：`-D` 的
可用键、`Boot.snapshot` 的字段、存根里的类型都由它派生。快照里存的是**合法
值**——路径一律绝对，布尔已解析：

| 键 | 值 | 相对基准 / 缺省 |
|---|---|---|
| `-Droot` | 绝对路径 | 相对当前目录；缺省为入口给定的项目根 |
| `-Ddata` | 绝对路径 | 相对项目根；缺省 `<root>/data` |
| `-Dconfig.file` | 绝对路径 | 相对当前目录；缺省无（退回 `<data>/config.json`） |
| `-Dconfig.fail-fast` | `1`、`true`、`yes`、`on` / `0`、`false`、`no`、`off` | 缺省 false |

- 非法值（空路径、词表外的布尔）→ 汇总成一条启动参数错误，退出码 3；
- 空值（`-Dconfig.file=`）等同未给，不报错；
- `-c` 写出引导键会按「未知的 -c 键」拒绝。

## 完整字段表

见 `src/lectora/components/config/structure.py` 的 `FIELDS`（唯一来源）。引导键（`root` / `data` /
`config.file` / `config.fail-fast`）不在表里：它们只由 `-D` 传，写进 `config.json`
不生效（会被当未知键告警）。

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
| `log.level` | str | `INFO` | 日志级别（支持分模块） |
| `log.file` | path_opt | `null` | 额外写入日志文件 |
| `log.stream` | str | `stdout` | 日志/进度条输出流（`stdout` / `stderr`） |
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
| `type.check.max-rate` | int | `-1` | 边界校验频率：`-1` = 每次都校验，`0` = 关闭，`N` = 每个校验点每秒最多 N 次（超出静默跳过） |
| `type.check.bucket-capacity` | int | `1024` | 节流桶与跳过计数表的条目上限 |
| `type.check.bucket-ttl` | int | `300` | 节流桶闲置回收秒数 |
| `type.check.report-interval` | int | `60` | 节流跳过汇总间隔秒数 |
| `type.strict` | bool | `false` | 边界校验失败是否抛错 |

### webview 插件配置（data/plugins/lectora.webview/config.json）

`browse`、HTTP 服务与浏览器授权由内置插件 `lectora.webview` 提供，配置不进入 core
的 `config.json`，而写在插件自己的数据目录；可用 `-cplugin:lectora.webview:KEY=VALUE`
临时覆盖。

| KEY | 类型 | 默认 | 说明 |
|---|---|---|---|
| `host` | str | `127.0.0.1` | browse 监听地址 |
| `port` | int | `8000` | browse 监听端口（1-65535） |
| `output_dir` | str | `""` | 导出任务完成后额外复制的目录（默认空） |
| `auth.token_ttl` | number | `86400` | browse token 单次有效期（秒）；`0` = 不过期 |
| `auth.token_max_ttl` | number | `2592000` | token 续期绝对上限（秒）；`0` = 不限制 |
| `auth.cookie_days` | int | `30` | cookie 有效天数（`0` = 会话级）；`token_max_ttl` 生效时改由它决定存活 |
| `auth.groups` | object | 内置默认组 | 网页权限组（配置后整体覆盖默认） |
| `auth.asking_code.length` | int | `6` | 人工核对码位数（0-64）；`0` = 退回 y/N 确认 |
| `auth.asking_code.shown_in_console` | bool | `true` | 是否把核对码打印到服务端控制台 |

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
| `type` | `ValueType` 适配器实例：负责原始值 → Python 值。`IntType` / `FloatType` 可带 `min` / `max`（闭区间）与 `strict`（`False` 时越界钳到边界，用于「负数没意义、归零即可」的字段）；`BoolType(strict=True)` 只认真/假词表；`OptionalType(inner)` 把 `None` / 空文本视为未给 |
| `default` | 缺省值；配置文件里没写就用它 |
| `description` | `--help` 键表与本文档字段表里的说明 |
| `validator` | 特异性处理（权限组归一、取值域校验等）；入参是适配后的值（`None` 跳过），返回替换值，非法抛 `ConfigAdaptFallback` |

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

- JSON 与命令行两条通道分开：配置文件里布尔就该是布尔、`int` 不收 `true`；`-c` 的文本由适配器宽松解析（`"true"` / `"YES"` / `"on"` 都认）。
- `-D` 的文本按引导键各自的词表严格解析（见「引导键」一节）：认不出就是启动参数错误。
- `-Dconfig.fail-fast=true` 时，以上问题**汇总后一次报错退出**（判定在 `ConfigComponent`，装载器只产出诊断）。

### 配置快照 config.snapshot

`AppConfig` 有两样东西：**配置快照** `snapshot`，以及配置诊断 `problems`
（`list[Problem]`，要不要因此终止由调用方决定）。快照按 id 层级访问，段名里的
`-` 换成 `_`：

```python
config.snapshot.tasks.product_ttl          # tasks.product-ttl
config.snapshot.export_config              # export-config
config.snapshot.export.warm_images         # export.warm-images
```

- 快照是配置值的**唯一存储**；
- 运行时是 `types.SimpleNamespace`；静态类型在 `src/lectora/components/config/schema.pyi`，由
  `tools/gen_schema_stub.py` 从 `src/lectora/components/config/structure.py` 的 `FIELDS` 生成
  （生成物入库，勿手改；`--check` 校验）；
- 引导期事实同构：`Boot.snapshot` 的类型在 `src/lectora/core/bootstrap/schema.pyi`，
  由同一生成器从 `BOOT_FIELDS` 生成；
- 数据源 / 导出格式的加载与缓存属于运行期环境（`session.get[SourcesComponent]()` /
  `session.get[FormatsComponent]()`），不在 `AppConfig` 上。

## 数据源条目（sources.json）

一个文件是数组，每项 = 一个源：

| 键 | 类型 | 缺省 | 说明 |
|---|---|---|---|
| `id` | str | 必填 | 唯一标识（`ns:bare`；裸名按 `builtin` 补齐） |
| `name` | str | 空 | 人读名（书名等）；展示层缺省回落 `id` |
| `description` | str | 空 | 一句话说明（不放名称） |
| `path` | str | `.` | 内容落点（相对 `content/`） |
| `method` | object | — | 取数方式（`type` + `params`） |
| `pipeline` | array | — | 步骤定义（str 项归一成 `{module, params}`） |
| `parallel` | bool | 自动 | 是否允许与其他源并发 |
| `tags` | array | `[]` | 标签；裸名按**源自身命名空间**补齐 |
| `update_policy` | object | 全 0 | 更新策略，见下 |
| `version` | int | 0 | 源定义版本；与锁记录不一致即视为过期 |

不写 `tags` 的源不属于任何组，`sources update` 不会默认选中它；要参与默认组
请写 `"tags": ["builtin:default"]`。旧的 `default` 键不再识别（未知键放行）。

### update_policy

| 键 | 类型 | 缺省 | 说明 |
|---|---|---|---|
| `interval` | float | 0 | 距上次成功多久算到期（秒）；0 = 不做间隔限制 |
| `minimal_interval` | float | 0 | 距上次尝试（含失败）的最小间隔 |
| `timeout` | float | 0 | 单源更新的取消时限；0 = 不限 |
| `max_failures` | int | 0 | 连续失败上限；超过后跳过，直到 `version` 变化或 `-f` |

`timeout` 是**协作式**的：到点只置取消标志，模块在检查点退出；卡在单次 HTTP
请求里的源要等该请求返回（线程无法安全强杀）。

### 锁文件

`data/lock/sources-lock.json` 按源标识记录状态，`sources update` 据此判到期：

```json
{
  "builtin:sc": {
    "last_success": {"version": 3, "time": "2026-11-01T08:00:00+00:00", "succeeded": true},
    "last_attempt": {"version": 3, "time": "2026-11-01T08:00:00+00:00", "succeeded": false},
    "failures": 2
  }
}
```

- 成功与失败都写；成功刷新 `last_success` 并把 `failures` 归零；
- `version` 与 `last_success.version` 不一致 → 到期（源定义变了）；
- 文件缺失 / 损坏 / 条目形态不对 → 按「无记录 = 到期」处理，不中断更新；
- 只读命令（`sources list` / `info`）只读不建文件。

判定顺序：无记录 → 到期；`failures >= max_failures` 且版本未变 → 跳过；未到
`minimal_interval` → 不到期；版本不一致 → 到期；超过 `interval` → 到期。

## 数据源 / 导出格式的命名（ns:bare）

`data/sources.json` 与 `data/exports.json` 的 `name`、以及 pipeline 里的
`module` 引用，用**同一套命名**（`src/lectora/utils/identifier.py` 的 `Identifier`）：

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
- 最后两条是 `replace`：模块名不变，参数整块替换（源侧 `split_on`、导出格式 `encoding`）。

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
`src/lectora/components/config/__init__.py` 模块 docstring 的目录表；插件自己的可写数据一律在
`data/plugins/<ns>/` 下（`config.json` + `contributions.json`）。

内容侧的一条相关口径：`content/<卷>/` 若**只有子目录、自己没有 `_index.md`**
（例如 `Sudugu/` 下直接摆书），读取时按**空卷**处理（标题取目录名、不落盘）
—— 目录本身就是节点，`_index.md` 只是它的元数据。`exist()` 仍只认物理节点，
所以索引会在真正写入时被补上（`write_index_if_missing`）。

## 插件声明（plugin.json，api_version 2）

插件的贡献项统一写在 `provides` 块里：**类别 → 声明**，由一张类别表驱动解析与
登记（新增类别只加一行，见 `src/lectora/components/plugin/kinds.py`）。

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

## 本地贡献覆盖层（contributions.json）

脚本 / 用户追加的**数据型**贡献写在
`data/plugins/<ns>/contributions.json`，与插件目录里的声明互不相干：

- 落 `data/`（不是 `assets/`）的依据是**谁管理、能不能重建**：`assets` 是缓存 /
  插件 / 模块多方管理的可重建资源，而「我要追加速读谷的第 3 本书」是用户意图，
  不可重建 —— 属于 `data`（主体管理的明确文件，见 `components/config/__init__.py` 的目录表）；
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
- 第二道约束（纵深防御）：只放行数据型类别；脚本 token 的 contribution 写权限
  在**签发期**按自身 ns 收敛（未钉死命名空间的模式直接丢弃）—— 数据会被当配置
  执行，写错命名空间后果不对称；
- `ctx.contribute(kind, ident, data)` 是这条 URI 的**薄包装**（没有第二条写路径）：
  权限不够会直接报错并提示该声明的权限。

「脚本能改什么」因此可以从它声明的权限里读出来，并随 token 一起吊销。这层是
**授权收敛 + 可审计**。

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

## webview 插件配置

`browse`、HTTP 服务与浏览器授权由内置插件 `lectora.webview` 提供，配置写在
`data/plugins/lectora.webview/config.json`（可用 `-cplugin:lectora.webview:KEY=VALUE`
临时覆盖）。顶层键为 `host` / `port` / `output_dir` / `auth`。

浏览器授权按**权限组**发放，组定义写在插件配置：

```json
"auth": {
  "cookie-days": 30,
  "groups": {
      "reader": {
        "label": "阅读正文与目录",
        "permission": ["get://content/**", "library://content/**"],
        "type": "required"
      },
      "task-view": {
        "label": "查看任务列表、详情与产物",
        "permission": ["get://task/list**", "get://task/types**",
                       "get://task/item/**"],
        "type": "default"
      },
      "task-manage": {
        "label": "取消与删除任务",
        "permission": ["get://task/cancel/**", "get://task/delete/**"],
        "type": "default"
      },
      "task-new-export": {
        "label": "创建导出任务",
        "permission": ["get://task/type/export/schema**",
                       "get://task/create/export**"],
        "type": "default"
      },
      "task-new-update": {
        "label": "创建数据源更新任务（会触网 / 写盘）",
        "permission": ["get://task/type/update/schema**",
                       "get://task/create/update**",
                       "get://assets/**",
                       "get://content/**",
                       "open://assets/cache/**",
                       "json://assets/sources/**",
                       "open://assets/sources/**",
                       "json://assets/plugins/**",
                       "open://assets/plugins/**",
                       "json://assets/modules/**",
                       "open://assets/modules/**"],
        "type": "optional"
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

### token 有效期与自动续期（auth.token-ttl / token-max-ttl）

签发的 browse token 是**短有效期 + 可续期**：页面打开期间自己延长授权，
用户不必重新申请。两个键分别约束"单次活多久"与"最长能活多久"：

```json
"auth": {
  "cookie-days": 30,
  "token-ttl": 3600,
  "token-max-ttl": 2592000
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

### 人工核对码（auth.asking-code）

申请授权时浏览器窗口会显示一串数字（核对码），终端要求**手敲同一个号码**
才放行（错即拒绝）——它只用于**人工比对**，防止误批准别的窗口 / 客户端的
申请，不是密钥、不是鉴权因子：

```json
"auth": {
  "asking-code": {
    "length": 6,
    "shown-in-console": true
  }
}
```

- `length`：核对码位数。`0` = 不使用核对码（退回 `y/N` 确认）；正数 = N 位
  数字；**负数非法**（配置解析期即报错）；
- `shown-in-console`：是否把核对码打印到服务端控制台。浏览器窗口**始终**
  显示核对码；关掉控制台打印意味着你必须看着浏览器窗口把号码敲进终端。


## 边界校验（type.*）

外部数据进出内部时按 TypedDict 契约校验形态（trycast）：

| KEY | 默认 | 含义 |
|---|---|---|
| `type.check.max-rate` | `-1` | `-1` = 每次都校验；`0` = 关闭；`N` = 每个校验点每秒最多 N 次，超出**静默跳过**（不等待） |
| `type.check.bucket-capacity` | `1024` | 节流桶与跳过计数表的条目上限 |
| `type.check.bucket-ttl` | `300` | 冷桶闲置回收秒数 |
| `type.check.report-interval` | `60` | 跳过汇总间隔秒数 |
| `type.strict` | `false` | 校验失败是否抛错；`false` 只记 WARNING，数据原样返回 |

- 校验范围：`sources.json` / `exports.json` / `plugin.json` / `trusted.json` /
  token 持久文件 / HTTP 入出口 JSON 等外部边界，只查声明的已知键类型，
  **未知键放行、不重建数据**。
- `config.json` **不走**这套契约校验：它的键树与形态由 `FIELDS` 驱动，诊断见
  「配置诊断（结构与取值）」一节。
- 节流按校验点的 `where` 分桶，各点配额独立；`where` 的变量部分（`/`、`:`、
  `#`、`[`、空白之后）在计数前归一化。首次访问某校验点直接放行一次。
- 被跳过的校验不写日志、只计数；每 `type.check.report-interval` 秒汇总一条
  `INFO`，按跳过量取前 8 个校验点。
- `max-rate = 0` 关闭边界校验；`-1` 是默认值。

### 内部运行时检查

typeguard import hook 不在主程序里，由 `tools/typeguard_hook.py` 经
`agent.py --agent:` 加载：

```bash
python agent.py --agent:tools/typeguard_hook.py browse
```

- 必须在 `agent.py` 入口：hook 只对安装之后导入的模块生效，`main.py` 启动时
  整条启动链已导入完毕。
- 全包检查 `lectora`；`lectora.typecheck` / `lectora.cli` /
  `lectora.components.module.builtins` / `lectora.components.plugin` 排除在外。
- 失败记录一条 `WARNING` 后继续执行，不中断业务。
- `python main.py` 没有内部检查；typeguard 是 dev 依赖。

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
任务、安全存储、URI 注册表、日志）都由组件声明、**显式注册**后按需构建；
首次获取时创建，创建即登记进收尾栈，`Session.close()` 逆序执行。

```
main(argv)
  ├── extract_reserved(argv)  → -c overrides / -D defines / tail
  ├── build_boot(defines) → load_boot → Boot(snapshot, problems)
  │     └── 相对路径落绝对（root←CWD、data←root、config.file←CWD）；有问题 → exit 3
  ├── Session(boot)
  │     ├── session.register[ConfigComponent](ConfigComponent.Params(overrides=..., enable_logging=True))
  │     ├── session.register[PluginViewComponent](PluginViewComponent.Params(overrides=...))
  │     └── session.register[CliComponent]()         # 显式注册；依赖由 @marks.dependencies 拉起
  ├── ConfigComponent（bootstrap 组件，注册即构造）
  │     ├── load_config(config_file, data_dir)       # 只读文件
  │     └── schema.load(raw, -c, root) → (problems, snapshot) → AppConfig
  ├── 日志（立即配置）                               # 收尾：flush + 移除 handler
  ├── 组件（首次 session.get[Component]() 时构造）：security / cli / uri_registry /
  │   plugin_view / plugin_registry / modules / catalog / tasks / library
  ├── 组件令牌：装配时从 ROOT 派生 component/<name>
  └── session.close()                                # LIFO 逆序
```

**停机顺序**（`Session.close()`，逆序执行）：

1. 内容库：停常驻下载线程（AssetStore）；
2. 任务管理器：拒绝新任务 → 等在跑任务（默认 30s）→ 超时协作式取消 → 停清理线程；
3. 插件注册表 / URI 注册表 / 安全管理器：丢弃引用；
4. 日志：flush 并摘掉 handler。

收尾**期间**资源仍可读（任务取消要用 security / tasks），全部跑完才置
「已收尾」；此后任何获取都直接抛错，不会再悄悄重建资源。

**组件声明**在 `src/lectora/core/session/marks.py`：组件类继承 `Component[T]`，
装饰器（`@marks.component` / `enable_if` / `dependencies` 等）把 spec 与 hooks 写在
类属性上；导入组件模块本身不注册。注册由调用方在 Session 实例上显式执行
（`session.register(C1, ...)` / `session.register[C1]()`），返回是否新增；
注册时执行 `postregister` 钩子拉起 `@marks.dependencies(...)` 声明的依赖（不做拓扑
排序，构造顺序仍由首次获取的惰性访问决定）。获取用 `session.get[C]()`（产出对象）、
`session.get_component[C]()`（组件实例）；组件类型由泛型 `Component[T]` 直接推导，
不需要类型存根或生成器。

**分级由调用栈决定**：命令不声明"要哪一级环境"——`sources list` 只碰
`session.get[ConfigComponent]()` 与 `session.get[SourcesComponent]()`，不会建 VFS；
`export` / `list` / `read` 走到 `session.get[LibraryComponent]()` 的那一刻才构建
Library 与 VFS。

**身份由入口授予**：`CliComponent` 装配时从 ROOT 派生 `component/cli`
（ROOT 由 SecurityComponent 取走并交 Session 持有至收尾）；CLI 的所有命令共用
这枚管理身份，命令自己既不选择也不派生身份。

`load_config` 只回答「配置文件里写了什么」（`data/config.json`，或 `-Dconfig.file`
指定的文件）。键校验、`-c` 合并、逐项适配与诊断都在
`src/lectora/utils/config` 的 `ConfigSchema.load` 里，两边共用同一张声明表；引导期
的 `Boot` 走同一套机制，表是 `src/lectora/core/bootstrap/structure.py` 的 `BOOT_FIELDS`。

## 使用示例

```bash
# 命令行覆盖（最高优先级）
python main.py -cplugin.trusted=true sources update

# 指定配置文件（忽略 data/config.json）
python main.py -Dconfig.file=my-config.json list

# 分模块日志
python main.py -clog.level=INFO,content.vfs=DEBUG sources update

# 文件日志
python main.py -clog.file=logs/debug.log sources update
```

## 依赖库

- `dotty-dict`：`.` 分隔的路径读写
- 自写 `_deep_merge`：递归 dict 合并（dotty-dict 的 update 是浅合并）
