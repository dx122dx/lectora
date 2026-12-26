<!-- SPDX-License-Identifier: AGPL-3.0-only -->
<!-- SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com> -->
# Agent 挂载与进程内调试

`agent.py` 是主程序的替代入口：先把 `--agent:` 指定的组件挂进进程，再把其余参数
原样交给 `lectora.cli.main`。不传 `--agent:` 时，行为与 `python main.py …` 完全一致。

调试控制台本身就是一个 agent，进程内求值，语句直接作用在运行中的对象上。

## 用法

```bash
python agent.py browse                                   # 等价于 python main.py browse
python agent.py --agent:tools/debug_repl.py browse        # 挂一个调试控制台
python agent.py --agent:tools/debug_repl.py=repl1 browse  # 指定管道名 repl1
python agent.py --agent:a.py --agent:b.py=x browse        # 多个，按命令行顺序
```

`--agent:` 之后到**首个** `=` 为文件路径，`=` 之后是**原始字符串**参数——
不分割、不转义、不解析，缺省为空串。

- 可写在子命令前后任意位置（首个裸 `--` 之前），按出现顺序执行。
- 文件路径按**当前工作目录**解析，与 `python script.py` 的约定一致；不存在则跳过该 agent。
- 首个裸 `--` 之后的 token 不扫描，留给 `scripts run` 的尾段。
- agent 声明会从参数里剥离，主程序看到的 argv 与直接跑 `main.py` 时相同。

## 钩子契约

agent 模块提供两个**可选**函数，缺失视为 no-op：

| 钩子 | 时机 | 执行位置 | 抛异常的后果 |
|---|---|---|---|
| `premain(args)` | 主程序启动前 | 主线程，按命令行顺序同步执行 | 打印堆栈，跳过该 agent（其 `agentmain` 也不再启动） |
| `agentmain(args)` | 主程序启动前 | 各自 daemon 线程，按同序启动 | 打印堆栈，只影响该 agent |

单个 agent 失败不阻断其余 agent 与主程序。`KeyboardInterrupt` 例外，会照常向上传播。

```python
# my_agent.py
def premain(args: str) -> None:
    """校验参数；抛异常就等于声明「本次不挂载」。"""

def agentmain(args: str) -> None:
    """在后台线程里干活，不要阻塞主线程。"""
```

## 共享命名空间

`agent.py` 在模块级创建进程内唯一的 `agentsShared`（`types.SimpleNamespace`），并在每个
agent 模块执行前注入为模块全局 `agentsShared`，供不同 agent 交换对象：

- 模块顶层代码、`premain`、`agentmain` 都可直接引用全局名 `agentsShared`；
- 不经 `agent.py` 加载时（如客户端脚本复用模块函数）没有注入，用
  `globals().get("agentsShared")` 取，别硬假设存在；
- 公共层只放通用约定；工具 / 组件把私有条目放进各自的子命名空间
  （调试工具用 `agentsShared._debugging_shared_namespace`）；
- agent 是 daemon 线程，进程退出不通知；写入条目自行约定键名、必要时加锁。

## 调试控制台

### 启动

终端一挂上 agent 启动服务：

```bash
python agent.py --agent:tools/debug_repl.py=repl1 browse
```

终端二连接：

```bash
python tools/debug_repl_client.py repl1          # 省略管道名则用 reader-debug-repl
python tools/debug_repl_client.py repl1 --timeout 30
```

客户端连之前先看两条 lock：没有服务端就直接报错退出，并给出该用的启动命令；已有别的
客户端在会话里就报出它的 PID，让你先关掉——两种情况都不干等。

管道名支持裸名（`repl1`，自动补 `\\.\pipe\`）与完整路径两种写法，两端校验规则一致。

同名管道只能有一个服务端实例：再起一个会告警「调试通道未建立」并跳过，服务本身照常启动。

### 通道

三路命名管道，客户端只做转发，不解析内容：

| 管道 | 方向 | 内容 |
|---|---|---|
| `<name>.in` | 客户端 → 服务端 | 用户敲的一行（已去换行） |
| `<name>.out` | 服务端 → 客户端 | 提示符、`print`、表达式结果、`input()` 提示 |
| `<name>.err` | 服务端 → 客户端 | `stderr` 与 traceback |

提示符由服务端发出：`>>> ` 收新语句，`... ` 等待缩进续行。空行结束代码块。

### 可直接访问的对象

```python
session          # 当前 Session
lib              # session.get[LibraryComponent]()，章节库
tasks            # 任务管理器
config           # 运行配置
args             # 命令行参数
agentsShared     # agent.py 注入的跨 agent 共享 SimpleNamespace
shared           # 调试共享私有子空间：agentsShared._debugging_shared_namespace
```

示例：

```python
>>> session.get[LibraryComponent]()
>>> config.snapshot.plugin.enabled
>>> tasks.list()
>>> help(lib)
```

### 按键

| 按键 | 行为 |
|---|---|
| `Ctrl+C` | 等待输入时丢弃当前行（含未闭合的块）；求值时中断正在执行的语句 |
| `Ctrl+D` | 退出客户端，服务端收尾后继续监听 |
| `Ctrl+Z` 回车 | 同 `Ctrl+D` |

中断通过 `PyThreadState_SetAsyncExc` 注入 `KeyboardInterrupt`，只在字节码边界生效：
纯 Python 循环立刻停下，阻塞在 C 扩展（`time.sleep`、网络 IO、管道写满时的写操作）
里的调用要等它自己返回。

### 重连与状态

客户端断开后服务端回到监听，重新运行客户端即可接着用。进程内已定义的变量与导入都在；
上一条会话没写完的代码块会被清掉，不会污染新输入。

### 已知限制

- 输出不设上限，`print` 刷屏会直接灌满终端；靠管道写满自然形成背压。
- `os._exit()` 会终止整个服务进程，无法拦截。
- lock 文件放在系统临时目录（`<TEMP>/reader-debug-repl/`），进程被强杀会留下残留。
  读取时按 PID 判活，进程已死就当作没占用，不需要手工清理；代价是 PID 被复用时可能误判。
- 调试通道**没有认证**：命名管道对本机任何进程可连，等同于开放一个能读写进程内对象的
  入口。只在受信任的本机环境使用，不要在有其他用户的机器上长期挂着。
