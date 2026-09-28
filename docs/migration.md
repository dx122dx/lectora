# 迁移指南

从旧目录结构迁移到新结构。手动执行，不提供自动脚本。

## 旧结构 → 新结构

| 旧路径 | 新路径 |
|---|---|
| `sources.json` | `data/sources.json` |
| `exportConfig.json` | `data/exports.json` |
| `.lgqm/plugins.trusted.json` | `data/lock/plugin-lock.json` |
| `assets/placeholder/*.json` | `data/lock/placeholder-*.json` |
| `assets/img/` | `assets/cache/images/` |
| `exports/` | `exports/`（不变） |
| `content/` | `content/`（不变） |

## 目录迁移（PowerShell）

```powershell
# 1. 建新目录
New-Item -ItemType Directory -Force `
    data, data\lock, `
    assets\cache, assets\cache\images, `
    assets\local\sources | Out-Null

# 2. 配置文件
if (Test-Path sources.json) {
    Move-Item sources.json data\sources.json
}
if (Test-Path exportConfig.json) {
    Move-Item exportConfig.json data\exports.json
}

# 3. 插件信任表
if (Test-Path .lgqm\plugins.trusted.json) {
    Move-Item .lgqm\plugins.trusted.json data\lock\plugin-lock.json
    Remove-Item .lgqm -Recurse -Force -ErrorAction SilentlyContinue
}

# 4. placeholder pipeline
if (Test-Path assets\placeholder) {
    Move-Item assets\placeholder\* data\lock\
    Remove-Item assets\placeholder -Force
}

# 5. 图片缓存
if (Test-Path assets\img) {
    Move-Item assets\img\* assets\cache\images\
    Remove-Item assets\img -Force
}
```

**注意**：`Move-Item` 跨盘时会变成 copy + delete，非原子；建议把仓库
放在同一盘内。若 `assets/img/` 下文件很多，先做一次磁盘空间检查。

## 章节内容迁移

K8（`pick-content` 归一化）启用后，**新产生**的章节 md 中的图片链接会
自动改写为 `url-bases://assets/sources/<ns>:<name>/@halu.image_bases?path=<rel>`；
data URI 落盘后改写为 `get://assets/cache/<name>`。

**旧 content/ 需要重新 `update`** 才能获得新格式：

```powershell
# 删除旧 content（可选，若不需要保留历史）
Remove-Item content -Recurse -Force

# 重新拉取
python main.py update lgqm.halu.lu:lzjluzijie
python main.py update lgqm.huijiwiki.com:huijiwiki
```

**或**只更新一部分：

```powershell
python main.py update lgqm.halu.lu:lzjluzijie
```

未归一化的老 md 中的无头链接，在 K9 上线后**不再被解析**（破坏性升级）。
若不想重跑，K10 提供一次性迁移脚本（可选）。

## 配置迁移

若原来用 `.lgqm/` 或其他位置放配置，迁移后：

1. **默认无配置**即可运行（`AppConfig` 默认值兜底）
2. 需要固化配置时，创建 `data/config.json`：

```json
{
  "content": "content",
  "plugin": { "trusted": true }
}
```

3. 或用 `--config FILE` 临时指定：

```powershell
python main.py --config prod.json update
```

## 回滚

新结构未破坏旧文件（手动迁移，旧文件被 `Move-Item` 移动）。
若要回滚：

```powershell
# 反向操作
Move-Item data\sources.json sources.json
Move-Item data\exports.json exportConfig.json
Move-Item data\lock\plugin-lock.json .lgqm\plugins.trusted.json
Move-Item data\lock\placeholder-*.json assets\placeholder\
Move-Item assets\cache\images\* assets\img\
```

`content/` 与 `exports/` 不变，无需回滚。

## 数据源配置调整

`image_bases` 从 `get-repo.params` 移到 `pick-content.params`：

**旧**：

```json
{
  "module": "get-repo",
  "params": {
    "archive_url": "...",
    "image_bases": ["https://cdn...", "https://raw..."]
  }
}
```

**新**：

```json
[
  {
    "module": "get-repo",
    "params": { "archive_url": "..." }
  },
  {
    "module": "pick-content",
    "params": {
      "image_bases": ["https://cdn...", "https://raw..."]
    }
  },
  "update-library"
]
```

`pick-content` 会把这些 base 写入
`assets/local/sources/{ns}/{name}/constants.json`，
由 `url-bases` Runner 在渲染时读取。

## 检查清单

迁移完成后：

- [ ] `data/sources.json` 存在
- [ ] `data/exports.json` 存在
- [ ] `data/lock/plugin-lock.json`（若之前信任过插件）
- [ ] `data/lock/placeholder-*.json`（若之前有占位符）
- [ ] `assets/cache/images/` 有历史图片缓存
- [ ] `assets/placeholder/` 不存在
- [ ] `assets/img/` 不存在
- [ ] `.lgqm/` 不存在
- [ ] `python main.py plugins` 正常列出
- [ ] `python main.py list` 正常

## 鉴权模型

**唯一鉴权点 = `SecurityManager.check`**，只在 `UriRegistry.resolve` 内部调用
（语法解析之后、origin 产出内容之前）。任何功能都要能通过内部 URI 访问，
于是"能不能访问"就等价于"这个 URI 过不过鉴权"。

    Parser    只做语法切分（runner / origin_type / path / query）
    origin    path + ctx → 内容（Path / value / Chapter / JsonFile / Url）
    Security  唯一鉴权点
    Runner    只判断收到的内容是否合法
    handler   只做 Response ↔ HTTP 的翻译

要点：

- **禁止外部鉴权**：不引入 Basic Auth / 第三方 auth 库 / 代理层；也不在
  handler 里自造门槛（`_is_authed` / token 字符串比较）——那就是外部鉴权。
- **未授权不解析**：鉴权在 origin 之前，未授权请求连 path 都不解析。
- **origin 产出内容**：`assets/x` → `Path`，`assets/x$a.b` → value，
  `content/x/` → Chapter（目录与章节同类型），`task/item/export/<tid>` →
  `JsonFile`，`task/new/export/<fmt>` → 新任务的 URI。产出什么不由
  Runner 意志转移，Runner 与 origin-type / path 均不接触。
- **文件类内容统一返回 `open` 的 IO**（先归一成绝对路径，可用 `f.name`），
  调用方负责关闭。
- **web token**：`POST /api/auth/request` 按 `config.json` 的权限组
  （`server.auth.groups`）签发，申请带 6 位人工核对码（`code`）+ 询问分组键
  （`client_id`），控制台打印同一号码并要求手敲、错即拒绝；通过后
  `Set-Cookie`（persistent，落盘 `data/lock/tokens.json`，cookie 带
  `Max-Age`）；通配符按组收窄
  （`get://task/new/export/**`、`get://task/item/export/**` 等，整串匹配、
  无隐式目录语义），非必要不授权。