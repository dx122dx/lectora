<!-- SPDX-License-Identifier: AGPL-3.0-only -->
<!-- SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com> -->
# 临高启明本地阅读器

基于公开数据源的本地阅读器：**目录树浏览**（多选、懒加载、目录页、wiki 延迟抓取）与 **txt / docx / pdf / epub 导出**。

## 快速开始

需要 Python ≥ 3.10。

```bash
uv sync                     # 运行依赖
uv sync --group dev         # 额外装测试依赖（pytest / xdist / cov）
uv sync --extra pypager     # 可选：纯 Python 分页器（否则回退 less / 直接打印）

python3 main.py browse                       # 启动 Web 阅读器 → http://127.0.0.1:8000
python3 main.py sources list                  # 列出数据源
python3 main.py sources info                  # 数据源详情（可加源名）
python3 main.py sources update                # 更新 lectora:default 组里到期的源
python3 main.py sources update -t=daily       # 只更新带 daily 标签的源
python3 main.py sources update huijiwiki      # 只更新指定源
python3 main.py list Halu/0004                # 列出目录
python3 main.py read Halu/0004/0001           # 终端阅读单章
python3 main.py export Halu/0004 -f lectora:epub
python3 main.py plugins check                 # 插件依赖检查
python3 main.py plugins trust sudugu     # 信任插件（写入 data/lock/plugin-lock.json）
```

## 命令行

`python main.py <命令> [选项]`：

| 命令 | 说明 |
|---|---|
| `browse` | 启动本地 Web 阅读器（由内置插件 `lectora.webview` 提供；`--host` / `--port` / `--open` / `-o` 导出目录） |
| `list [路径]` | 列出目录，省略 = 根 |
| `read 路径 [--raw]` | 终端阅读单章，`--raw` 只输出正文 |
| `export [目标 …] -f 格式` | 导出；`-f` **必填**，`-o` 输出目录、`--name`、`--override` 等 |
| `sources list \| info [源 …] \| update [源 …]` | 数据源：`list` 列表、`info` 详情（只读）；`update` 才真正更新（`-j` 并行度，默认 2；`--override` 临时覆盖参数），只有 `update` 会触网 |
| `plugins list \| info [名 …] \| check [名 …] \| trust 名 … \| untrust 名 … \| config …` | 插件诊断、信任与配置；`info` 省略名 = 全部；`check` 只做依赖检查（不执行插件代码），有缺失时退出码 5 |
| `contributions list \| info \| remove \| path` | 查看贡献；`remove` 只删 dynamic 层，新增请直接改配置文件 |
| `tokens list \| info \| issue \| revoke \| prune` | 持久化 token 管理；只改盘，运行中的 browse 需重启 |
| `tasks list \| info \| prune` | 任务查看与按策略清理；`list/info` 只读 |
| `help [主题]` | 显示根帮助 / 命令帮助 / 主题小节 |

- 导出目标可为目录（整卷）、单章或范围（`Halu/0004/0001-0010`），逗号分隔多个；省略 = 全部。
- `export` 常用选项：`--font` / `--size` / `--line-height` / `--page-size`（A4、A5、B5、16K）/ `--margin-top|bottom|left|right` / `--no-header` / `--no-page-numbers` / `--encoding`（TXT）/ `--warm-images` / `--no-warm-images`。
- 正文按 Markdown 结构渲染：标题 / 列表 / 引用 / 代码块 / 表格 / 脚注（文末注区）/ 任务列表；原始 HTML 只放行基本行内标签，其余按字面文本显示。网页与导出（docx / pdf / epub / txt）读同一套解析结果。
- TXT 渲染：`lectora:txt-render`（结构化：列表标记、表格转制表符、脚注注区），由 `data/exports.json` 的格式条目决定是否启用（示例见下）。
- 数据源 / 格式 / 模块名统一 `命名空间:名字`；本地配置默认 `lectora:`，裸名等价（内置优先 + 插件唯一匹配）。
- 全局选项（子命令前后均可）：`-cKEY=VALUE` 配置覆盖、`-DKEY=VALUE` 引导键（含 `-Dconfig.file=FILE`）；停用插件用 `-cplugin.enabled=false`。
- 引导键（`-D` 专用）：`-Droot=PATH`、`-Ddata=PATH`、`-Dconfig.file=FILE`、`-Dconfig.fail-fast=true`；`-c` 不接受引导键（会报未知选项）。边界校验用 `-ctype.check.max-rate=N` 或 `config.json` 的 `type.check.*`；内部运行时检查走 `python agent.py --agent:tools/typeguard_hook.py`。
- `python main.py --help` 打印全部键位表与更多示例；完整命令 / 退出码 / 分页说明见 [`docs/cli.md`](docs/cli.md)。

## 进程内调试

`agent.py` 是主程序的替代入口，可在启动前挂载 `--agent:` 指定的组件：

```bash
python3 agent.py --agent:tools/debug_repl.py=repl1 browse   # 终端一：服务照常起
python3 tools/debug_repl_client.py repl1                    # 终端二：调试控制台
```

终端二输入 Python 语句，直接在服务进程内对 `session` / `lib` / `tasks` / `config` / `args`
求值，`Ctrl+C` 中断语句，`Ctrl+D` 退出。不传 `--agent:` 时与 `python3 main.py` 完全一致。

钩子契约、通道协议、按键语义与限制见 [`docs/agents.md`](docs/agents.md)。

## Web 阅读器与授权

`browse` 命令、HTTP 服务、浏览器授权与页面外壳都由内置插件 `lectora.webview` 提供；
阅读与任务页面分别是 `lectora.webview.reader` / `lectora.webview.tasks` 整页应用插件。

```bash
python3 main.py browse                     # → http://127.0.0.1:8000
python3 main.py browse --open              # 启动后自动打开浏览器
python3 main.py -cplugin:lectora.webview:host=0.0.0.0 -cplugin:lectora.webview:port=9000 browse   # 局域网访问
```

首次连接浏览器会显示一枚**核对码**，需在启动终端手敲同一个号码才放行（错即拒绝）。
授权按**权限组**（阅读 / 资源 / 导出 / 授权管理等）发放，可在页面「授权」面板查询、
撤销、手动续期。

签发的凭证是**短有效期 + 自动续期**：默认单次 24 小时（插件配置 `auth.token_ttl`），
页面打开期间自己续期，最长不超过签发起 30 天（`auth.token_max_ttl`，到点只能重新
申请）；cookie 的存活时间与这个绝对上限对齐，不会被浏览器先丢掉。想在长会话里保持
授权，什么都不用做。

插件配置在 `data/plugins/lectora.webview/config.json`（可用 `plugins config` 读写），
字段包括 `host` / `port` / `output_dir` 与 `auth.*`；权限组、核对码与续期时长说明见
`docs/config.md` 的「webview 插件配置」一节。

## 前端开发

前端源码位于 `frontend/`（React + TypeScript + Vite），拆为 shell / reader / tasks
三个应用；构建产物分别写入并提交到三个内置插件（`lectora.webview`、
`lectora.webview.reader`、`lectora.webview.tasks`）的 `static/`。运行 `browse` 只需
已入库的构建产物；改动前端或重新构建时需要 Node.js。

```bash
pnpm --dir frontend install                 # 安装前端依赖
pnpm --dir frontend dev                     # shell 开发服务；另开终端运行 python3 main.py browse
pnpm --dir frontend test                    # Vitest + React Testing Library
pnpm --dir frontend typecheck               # tsc --noEmit
pnpm --dir frontend lint                    # ESLint
pnpm --dir frontend build                   # 构建三个应用并写入各自内置插件 static/，提交前必须运行
pytest tests/webview/test_frontend_build_sync.py   # 校验入库产物与源码构建结果一致
```

`.github/workflows/frontend-sync.yml` 在 CI 中执行同样的类型检查、Lint、单测、构建与
`git diff` 同步检查。

## 数据源与插件

| 插件 | 内容 | 自带源 |
|---|---|---|
| `lgqm.huijiwiki.com` | 灰机 wiki 同人作品列表（正文延迟抓取） | `huijiwiki` |
| `lgqm.halu.lu` | 临高启明公开图书馆（正文 33 卷）、北朝旧贴 | `lzjluzijie`、`sc` |
| `sudugu` | 速读谷单本小说（一条源 = 一本书） | 空数组，加书见 `plugins/sudugu/README.md` |

- `python3 main.py sources list` / `sources info [源名]` 只读查看；`sources update` 更新（不带名字也不带 `-t` = 更新 `lectora:default` 组里**到期**的源）；三者共用 `NAME` / `-t` / `--out-of-date` 筛选，结果取交集。插件自带的 `sources.json` 无需配置。裸命令 `update` 不再执行更新：跑它会给出提示并以退出码 2 结束。
- 源的 `tags` 决定它属于哪些组，`update_policy`（`interval` / `minimal_interval` / `timeout` / `max_failures`）决定多久更新一次；上次更新时间记在 `data/lock/sources-lock.json`。字段表见 `docs/config.md`。
- 本地新增源写 `data/sources.json`（`config.snapshot.sources` 支持多文件）。
- 插件首次加载需确认信任（记入 `data/lock/plugin-lock.json`）；无人值守可用 `-cplugin.trusted=true` 跳过询问，也可先用 `python3 main.py plugins trust <插件>` 提前信任（显式命令即确认，不再询问）。

## 配置与数据目录

`data/` 下的运行期文件不随仓库分发：

| 文件 | 作用 | 缺失时 |
|---|---|---|
| `data/config.json` | 主配置 | 用内置默认 |
| `data/sources.json` | 本地数据源（默认路径） | 只用插件自带源 |
| `data/exports.json` | 导出格式（pipeline 定义） | `export` 无可用格式 |
| `data/lock/` | 插件信任表、token、源更新状态（`sources-lock.json`）等运行期状态 | 自动生成 |

导出格式的最小示例（照此扩展）：

```json
[
  {
    "id": "lectora:txt",
    "name": "纯文本",
    "description": "导出为 .txt 纯文本",
    "pipeline": [
      {"module": "lectora:txt-render", "params": {"encoding": "utf-8"}},
      "lectora:export-files"
    ]
  }
]
```

- 配置优先级：`-cKEY=VALUE` > `-Dconfig.file=FILE` > `data/config.json` > 内置默认。
- 完整字段表见 [docs/config.md](docs/config.md)；常用覆盖：`-clog.level=INFO,content.vfs=DEBUG`、`-clog.file=logs/debug.log`、`-cexports=out/`。

## 目录结构

```
main.py             入口
agent.py            入口（可挂 --agent: 组件，见 docs/agents.md）
tools/              调试控制台 agent 与客户端
frontend/           前端源码（React + TypeScript + Vite，pnpm 管理）
src/lectora/        包（源码根 src/ 只上 sys.path，本身不是包）
  __init__.py       typeguard hook 唯一安装点
  typecheck.py      类型模式与边界校验（只能依赖标准库 + trycast）
  cli/              命令行引导（-c/-D 剥离、Boot、Session、异常兜底）
  facade/           插件侧对外契约（Facade）
  builtin_plugins/  随包发行的内置插件（同一加载/贡献契约）
    lectora.webview/          browse 命令、HTTP 服务、浏览器授权、页面宿主与 URI 网关
    lectora.webview.reader/   阅读整页应用
    lectora.webview.tasks/    任务整页应用
  core/             生命周期机制：session/（组件表 / 惰性创建 / 收尾）、bootstrap/
  utils/            通用工具：console、http、identifier、json、paths、config/ 引擎等
  lib/              非组件库：markdown/
  components/       组件域，每个域包的 Component 声明在 component.py：
    cli/            命令解析与执行（session.get[CliComponent]() / CliComponent）
    config/         配置装载与 ConfigComponent
    paths/          目录布局与 PathsComponent
    security/       权限与 token（manager.py 实现 / component.py 组件）
    content/        章节库（VFS / Library）
    module/         模块注册与 manifest（builtins/ 里是内置 pipeline 模块）
    contribution/   Kind 契约与 Session 级贡献登记表
    plugin/         插件加载、hooks、声明适配与本地覆盖层
    resource/       内部 URI（origins / uri / runners）与资源缓存
    catalog/        数据源 / 导出格式：模型、加载与运行期视图
    task/           任务状态与淘汰
    pipeline/       pipeline 装配、执行与导出
plugins/            站点插件（各带 sources.json 与模块）
docs/               配置 / 内部 URI / Agent 规范
tests/              pytest 测试
data/ assets/ content/ tasks/     运行期数据（不入 git）
```

## 更多文档

- [docs/agents.md](docs/agents.md) — Agent 挂载（`--agent:`）与进程内调试控制台
- [docs/facade.md](docs/facade.md) — **公开 API**（Facade 子域 / 返回类型 / FacadeError 契约）
- [docs/config.md](docs/config.md) — 配置字段表、网页权限组、类型安全模式
- [docs/internal_uri.md](docs/internal_uri.md) — 内部 URI 规范（Facade 的实现细节）

## 测试与覆盖率

```bash
uv sync --group dev                     # 先装测试依赖
pytest -q                               # 并行跑非 e2e 测试（默认 -n auto -m 'not e2e'）
pytest -q -m e2e                        # 单独跑 e2e 慢组（子进程 / HTTP）
pytest -q -m 'e2e or not e2e'            # 全量（含 e2e）
pytest -q -n 0                          # 串行跑测试（单文件调试用）
```

覆盖率必须用**串行**测量，否则数字偏低：

```bash
coverage erase
coverage run -m pytest -q -n 0 -m 'e2e or not e2e'  # 串行全量；尊重 pyproject.toml 的 [tool.coverage]
coverage report
```

注意：`-n auto`（xdist 并行）下 coverage 合并 worker 数据时会丢弃部分文件，`builtins/` /
`webview/` / `fonts` 等模块显示 0%，总覆盖率被严重低估（约 27%，真实约 68%）—— 并行数字只能
看趋势。`.coveragerc` 加 `concurrency = multiprocessing` 会更差（约 19%）。