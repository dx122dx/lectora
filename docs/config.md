# 配置规范

## 优先级

```
-cKEY=VALUE  >  --config FILE  >  data/config.json  >  AppConfig 默认
                ↑ 存在时忽略 data/config.json
```

`--config FILE` 是**显式指定**，语义上**完全替代**默认路径；
不叠加、不回落到 `data/config.json`。

## JSON 结构

`data/config.json` 与 `--config FILE` 共用同一格式：

```json
{
  "root": ".",
  "content": "content",
  "exports": "exports",
  "assets": "assets",
  "sources": ["data/sources.json"],
  "export-config": ["data/exports.json"],
  "plugins": "plugins",

  "plugin": {
    "enabled": true,
    "trusted": false,
    "strict": false
  },

  "log": {
    "level": "INFO",
    "file": null
  },

  "wiki": {
    "base": "https://lgqm.huijiwiki.com"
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
  }
}
```

嵌套形式与 `-cKEY=VALUE` 的扁平形式一一对应：

| 嵌套 key | 扁平 key |
|---|---|
| `plugin.enabled` | `plugin-enabled` 或 `plugin.enabled` |
| `log.level` | `log-level` |
| `log.file` | `log-file` |
| `log.stream` | `log-stream` |
| `wiki.base` | `wiki-base` |
| `server.host` | `server-host` |
| `server.port` | `server-port` |
| `server.auth.cookie-days` | `server-auth-cookie-days` |
| `server.auth.token-ttl` | `server-auth-token-ttl` |
| `server.auth.token-max-ttl` | `server-auth-token-max-ttl` |
| `server.auth.groups` | `server-auth-groups`（JSON 文本） |
| `server.auth.asking-code.length` | `server-auth-asking-code.length` |
| `server.auth.asking-code.shown-in-console` | `server-auth-asking-code.shown-in-console` |
| `export.warm-images` | `export-warm-images` |

命名规则：嵌套 key 用 `.` 分隔；顶层 key 若本身含 `-`，
`-c` 形式保留 `-`，JSON 形式用 `.` 拆分。

## 完整字段表

见 `src/core/config.py` 顶部 `FIELDS` 常量表（唯一来源）。

| KEY | 类型 | 默认 | 说明 |
|---|---|---|---|
| `root` | path | `.` | 项目根目录 |
| `content` | path | `content` | 章节库根目录 |
| `exports` | path | `exports` | 导出目录 |
| `assets` | path | `assets` | 资源缓存根目录 |
| `sources` | path_list | `data/sources.json` | 数据源配置文件 |
| `export-config` | path_list | `data/exports.json` | 导出格式配置 |
| `plugins` | path | `plugins` | 插件目录 |
| `plugin.enabled` | bool | `true` | 是否加载插件 |
| `plugin.trusted` | bool | `false` | 跳过信任询问 |
| `plugin.strict` | bool | `false` | 加载失败是否终止 |
| `log.level` | str | `INFO` | 日志级别（支持分模块） |
| `log.file` | path_opt | `null` | 额外写入日志文件 |
| `log.stream` | str | `stdout` | 日志/进度条输出流（`stdout` / `stderr`） |
| `wiki.base` | str | `https://lgqm.huijiwiki.com` | 外链重写默认域名 |
| `server.host` | str | `127.0.0.1` | browse 监听地址 |
| `server.port` | int | `8000` | browse 监听端口 |
| `server.auth.cookie-days` | int | `30` | 网页授权 cookie 有效天数（`0` = 会话级）；`token-max-ttl` 生效时改由它决定 cookie 存活 |
| `server.auth.token-ttl` | int | `3600` | browse token **单次**有效期（秒）：页面会自动续期；`0` = 不过期 |
| `server.auth.token-max-ttl` | int | `2592000` | token 续期的**绝对上限**（自签发起算的秒数）；`0` = 不限制 |
| `server.auth.groups` | json | 内置 5 组 | 网页可申请的权限组（配置后**整体覆盖**内置默认） |
| `server.auth.asking-code.length` | int | `6` | 授权人工核对码位数：`0` = 不使用（退回 y/N），正数 = N 位数字；**负数非法**，上限 `64`（超出即拒绝：位数要人工手敲，且前端会按位数分配内存） |
| `server.auth.asking-code.shown-in-console` | bool | `true` | 是否把核对码打印到服务端控制台（浏览器窗口**始终**显示） |
| `export.warm-images` | bool | `true` | 导出时预热图片 |
| `type.mode` | str | `productive` | 类型安全模式：`trace` / `debug` / `productive` / `optimized`（见下） |
| `type.strict` | bool | `false` | 边界校验失败是否抛错（默认仅记录告警） |

## 数据源 / 导出格式的命名（ns:bare）

`data/sources.json` 与 `data/exports.json` 的 `name`、以及 pipeline 里的
`module` 引用，用**同一套命名**（`src/core/identifier.py` 的 `Identifier`）：

- 本地配置默认命名空间 `builtin`：写 `{"name": "builtin:txt"}`、
  `{"module": "builtin:txt-render"}`；**裸名等价**（`"txt"` / `"txt-render"`），
  读入时统一补成 `builtin:`；
- 插件配置默认命名空间是插件名：裸名补成 `<插件>:…`；
- `-f FORMAT` 与 `--override NAME$…` 按标识比较，`txt` 与 `builtin:txt`
  指同一个格式；
- 模块支持的选项以模块 manifest 为唯一权威：`get://modules/<ns>:<bare>`
  给出 `user_params` / `params_schema`（`enum` = 闭合取值，`examples` = 建议值），
  导出面板按它显示选项。

内置 TXT 渲染有两个模块，选项相同、输出观感不同：

| 模块 | 输出 |
|---|---|
| `builtin:txt-render` | 结构化纯文本：列表保留标记、表格转单元格制表符、脚注在文末成「注：」区 |
| `builtin:txt-render-legacy` | 旧版剥壳渲染：Markdown 标记被剥掉，表格 / 链接保持原文观感 |

想要旧观感的格式条目，把 pipeline 的 `module` 指向后者即可（两者参数一致）。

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
        "permission": ["get://task/new/export", "get://task/item/export"],
        "type": "optional"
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

## 类型安全模式（type.mode / type.strict）

reader 内置四级类型安全模式，由环境变量或命令行开关选择：

| 模式 | 含义 | 边界校验 | 内部运行时检查（typeguard hook） |
|---|---|---|---|
| `trace` | 排障最严 | 全开 | 全包 `src` + `ALL_ITEMS` + 记录并继续 |
| `debug` | 开发检查 | 全开 | 仅关键模块白名单 + `FIRST_ITEM` + 失败即抛 |
| `productive` | **默认** | 仅边界 `trycast` | 关闭 |
| `optimized` | 最高性能 | 关闭（纯透传） | 关闭 |

- **边界校验**：对 `config.json` / `sources.json` / `exports.json` / `plugin.json` /
  `trusted.json` / token 持久文件 / HTTP 入出口 JSON 等外部边界做「已知键宽容」
  校验——只查声明的已知键类型，**未知键放行、不重建数据**。失败默认只记
  `WARNING`（日志前缀 `[typecheck]`），不改变任何控制流。
- **内部运行时检查**：`trace` / `debug` 通过 typeguard import hook 对后续 `import`
  的 `src` 模块做注解检查。`trace` 记录并继续（适合排查噪声），`debug` 失败即抛。
- **热路径豁免**：逐章节渲染等热路径不逐项校验，仅整包 payload / 整个配置文件
  校验一次；章节响应等高频出口仅在 `trace` / `debug` 下校验。

### 模式来源（优先级：CLI > 环境变量 > 默认）

```bash
# 环境变量
export READER_TYPE_MODE=trace
export READER_TYPE_STRICT=true

# 命令行（与 -c 键名同一套拼法，必须早于任何 src 子模块加载）
python main.py -ctype.mode=trace browse
python main.py --type-mode debug --type-strict sources --update
```

> 注意：`type.mode` 来自**配置文件**时，因 hook 已在 `src/__init__.py` 按
> env / CLI 安装完毕，无法追溯已导入的模块——此时内部运行时检查不会生效，
> 仅边界校验立即生效。请改用 `-ctype.mode=` 或环境变量开启 `trace` / `debug`。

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

## 加载流程

```
main(argv)
  ├── _extract_overrides(argv)  → cli_overrides: dict[str, str]
  ├── 剥离 --config FILE        → config_file: Path | None
  ├── AppConfig.from_args(args, default_root)
  │     └── AppConfig.__init__(root, overrides, raw=load_config(...))
  │           └── 逐字段：raw > overrides > default
  └── setup_logging(config.log_level, config.log_file)
```

`load_config(*, cli_overrides, config_file, data_dir)`：

```python
merged = {}
if config_file is None and (data_dir / "config.json").is_file():
    merged = deep_merge(merged, read_json(data_dir / "config.json"))
if config_file is not None:
    merged = deep_merge(merged, read_json(config_file))
if cli_overrides:
    d = dotty(merged)
    for k, v in cli_overrides.items():
        d[k] = v
    merged = dict(d)
return merged
```

## 使用示例

```bash
# 命令行覆盖（最高优先级）
python main.py -cplugin.trusted=true sources --update

# 指定配置文件（忽略 data/config.json）
python main.py --config my-config.json list

# 分模块日志
python main.py -clog-level=INFO,content.vfs=DEBUG sources --update

# 文件日志
python main.py -clog-file=logs/debug.log sources --update
```

## 依赖库

- `dotty-dict`：`.` 分隔的路径读写
- 自写 `_deep_merge`：递归 dict 合并（dotty-dict 的 update 是浅合并）