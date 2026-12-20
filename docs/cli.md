<!-- SPDX-License-Identifier: AGPL-3.0-only -->
<!-- SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com> -->
# 命令行参考

`python main.py <命令> [选项]`。保留参数 `-c/-D` 在 argparse 之前剥离，
可出现在子命令前后任意位置；首个裸 `--` 之后原样交给命令。

实现分两层：`src/lectora/cli/` 只做引导（保留参数剥离、Boot、Session、异常兜底），
命令树在 `src/lectora/components/cli/`，经 `session.get[CliComponent]().run(argv)` 访问。

命令树由节点（`CommandNodeBase`）组成：每个层级一个节点，自己声明 argparse 参数、
帮助节与所需权限，用 `@父节点.register(name, permissions=...)` 注册，注册顺序即帮助
顺序。执行沿同一棵树下钻，parser 与行为只有一份声明。声明了 `permissions` 的节点在
首次使用身份时从最近的有身份祖先派生自己的子 token；未声明表示该命令不使用身份。
`--` 之后的尾段由 `cli.run` 切出并原样注入解析结果，供 `scripts run` 透传。

## 命令树

| 命令 | 子命令 | 说明 |
|---|---|---|
| `browse` | — | 启动 Web 阅读器；`--host/--port/--open/-o` |
| `list [PATH]` | — | 列目录；`PATH` 不存在 → 退出 4 |
| `read PATH` | — | 终端阅读单章；`--raw` 只输出正文 |
| `export [SPEC …]` | — | 导出；**`-f/--format` 必填**；`--list` 列可用格式；`-o/--name/--override` |
| `sources` | `list` / `info` / `update` | 三者共用 NAME / 标签 / 到期筛选；`update` 才触网/写盘 |
| `contributions` | `list` / `info` / `remove` / `path` | 查看登记项；`remove <KIND> <NS:NAME>` 只删 dynamic 层 |
| `plugins` | `list` / `info` / `check` / `trust` / `untrust` / `config` | 不加载插件代码；`info` 省略名 = 全部 |
| `scripts` | `list` / `info` / `run` | `run` 会加载并执行插件代码 |
| `tokens` | `list` / `info` / `issue` / `revoke` / `prune` | 持久化 token 管理；只改盘 |
| `tasks` | `list` / `info` / `prune` | `list/info` 只读；`prune` 按策略清理 |
| `help [TOPIC]` | — | 根帮助 / 命令帮助 / 主题小节 |

## 帮助与分页

- `-h/--help` 与 `help [TOPIC]` 共用同一套 Rich 渲染；根帮助末尾有目录，
  目录项给出 `main.py help <slug>`。
- 每个命令帮助末尾另附「全局选项」与「相关退出码」摘要；完整退出码表见
  `main.py help exit-codes`。
- 主题 slug 由帮助节动态生成（当前：`config` / `examples` / `exit-codes`），
  命令名也可作为主题。
- 长输出优先 `pypager`（可选 extra），否则回退 `less.exe`，再否则直接打印。
  非 TTY、`NO_PAGER=1`、`READER_PAGER=cat` 不分页。
- 安装分页器：`uv sync --extra pypager`（Windows 也可直接使用 `less.exe`）。

```bash
python main.py help
python main.py help export
python main.py help exit-codes
```

## 退出码

| 码 | 含义 |
|---|---|
| 0 | 成功 / 幂等 no-op / 无源可更新 |
| 1 | 未分类运行期失败；批量操作全部失败 |
| 2 | 用法 / 参数格式错误（argparse、`-D` 形态、digest 多义等） |
| 3 | 配置键 / 配置内容错误（未知 `-c`/`-D` 键、配置文件/覆盖表） |
| 4 | 目标不存在（源/插件/脚本/章节/格式/贡献/token/task；`list` 路径） |
| 5 | 依赖 / 环境缺失（`plugins check`、插件加载、插件未启用） |
| 6 | 批量操作部分失败（`sources update`、`plugins trust`） |
| 7 | 鉴权拒绝（URI `unauthorized`、派生权限不足） |
| 8 | 任务执行失败（导出/脚本任务 error） |
| 130 | Ctrl+C 中断 |
| 脚本码 | `scripts run` 原样透传，可能与上表同值 |

补充：

- `-Dlog.level=DEBUG`（键不存在）→ 3；`-Daaa`（缺 `=`）→ 2。
- `-Droot=`（引导键的值非法）→ 3；`-Dtype.mode=trace`（已不是引导键）→ 3。
- `-croot=…`（引导键用错通道）→ 3；`-cplugin:` 形态错 → 2。
- `sources update` 无源 / 无目标（都被筛掉）→ 0；部分失败 → 6；全部失败 → 1；
  NAME 未找到 → 4。
- `plugins check` 有缺失 → 5；`plugins trust` 部分成功 → 6、全部不可用 → 5。
- `tokens issue --kind root` → 2；`tokens revoke cli|app` → 7。

## sources

```bash
python main.py sources list   [NAME …] [-t TAG]… [--out-of-date] [-f]
python main.py sources info   [NAME …] [-t TAG]… [--out-of-date] [-f]
python main.py sources update [NAME …] [-t TAG]… [--out-of-date] [-f] [-j N] [--override RULE]…
```

- 三个子命令共用同一套筛选，结果取**交集**：`NAME`、标签、到期、失败上限。
- `-t=a,b` → 命中 a 或 b（组内 OR）；`-t=a -t=b` → 同时命中 a 与 b（组间 AND）；
  `-t` 不带值 = `builtin:default`。给值请写 `-t=X`——`-t X` 会把 `X` 当成标签值。
- `update` 不带 NAME 也不带 `-t` = `-t builtin:default --out-of-date`。
- `--out-of-date` 按 `update_policy` 与 `data/lock/sources-lock.json` 判定；
  `-f/--force` 只解除「连续失败达到上限」这一道限制，不改变到期判定。
- 标签裸名按 `builtin` 补齐（源内的标签按源自身命名空间补齐），支持 `ns:*` 等通配。

## contributions

```bash
python main.py contributions list [--layer all|static|dynamic] [--kind K] [--ns NS]
python main.py contributions info [KIND] [NS:NAME] [--layer …] [--ns NS]
python main.py contributions remove KIND NS:NAME
python main.py contributions path [NS]
```

- **不支持 add**：新增贡献请直接编辑 `data/plugins/<ns>/contributions.json`。
- `remove` 只删 dynamic 层；`NS:NAME` 必须是限定名；静态声明请改插件文件。
- `--layer dynamic`、`remove`、`path` 不加载插件代码；`all/static` 会加载。

## tokens

```bash
python main.py tokens list [--name N] [--kind K] [--long]
python main.py tokens info DIGEST
python main.py tokens issue [--kind runtime|persistent|ephemeral] \
    [--name N] --permissions 'a,b' [--ttl S] [--note N] \
    [-p/--print [console|FILE]]
python main.py tokens revoke NAME
python main.py tokens prune
```

- `DIGEST` 支持唯一前缀（至少 8 位）；`revoke NAME` 撤该名字区（含全部后代）。
- `--name` 是**相对签发节点身份**的一段；省略 = 自动生成随机段。签发后的完整
  名字是 `<节点名>/<name>`（例如 `component/cli/tokens/issue/ext`），
  用 `tokens list --name component/cli` 查看；含内部身份的名字区不可撤销。
- `issue` 默认 `persistent`；`--ttl` 省略 = 不过期；不读 `server.auth.*`。
- `-p` 默认 `console`（明文写 stdout、元数据写 stderr）；`-p FILE` 写文件，
  文件已存在则拒绝。明文只显示一次。
- `list/info` 不返回明文；ROOT 与内部 `component/*` 身份不出现在列表中。
- **跨进程**：只改 `data/lock/tokens.json`；运行中的 browse 不感知，需重启。
  线程内调试请直接使用 `session.get[SecurityComponent]()`，本 CLI 不做 IPC。

## tasks

```bash
python main.py tasks list [--kind K] [--state S]
python main.py tasks info ID|KIND:KEY [--logs N]
python main.py tasks prune
```

- `list/info` 只读；超期项在 `将清理` 列标记。
- `prune` 按 `tasks.*` 策略删除过期任务/产物/孤儿目录，打印清理条数。
- 不提供 `cancel`（跨进程无 IPC）、`--dry-run`、`--all`。

## 身份

`CliComponent` 装配时由 ROOT 派生根节点的管理身份（`component/cli`，权限 `*://**`）。
ROOT 派生完即由 Session 持有至收尾，运行期没有途径再造。

命令节点在 `register(permissions=...)` 里声明自己要申请的权限，首次用身份时从最近的
有身份祖先派生 `component/cli/<命令路径>` 子 token（note 以 `internal:` 开头，`tokens
list` 不可见）。未声明的节点不使用身份，访问即报错 —— 需要身份的命令必须显式声明。
占位符流水线另有自己的最小权限身份，由占位符组件声明。
