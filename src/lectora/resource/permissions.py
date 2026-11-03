# -*- coding: utf-8 -*-
"""启动期身份的能力集合。

权限串是 URI 通配符（与 ``SecurityManager.check`` 同一套语义）；签发在
``lectora/cli/_main.py`` 的启动序列里完成（``ROOT → cli → app``，另加占位符专用
身份），命令层只收到入口授予的那一枚 token。
"""

#: CLI 的**管理身份**权限：CLI 是进程所有者，要覆盖任意源 / 脚本 / 导出模块
#: 声明的权限（source_permissions 来自插件模块，无法在签发时枚举），因此能力
#: 与 ROOT 等价；区别在身份（runtime、prefix=cli、不落盘、可吊销）。
CLI_PERMISSIONS = ("*://**",)

#: CLI 的**只读身份**权限：读内容 / 读资源 / 展开 base / 查配置 / 视图。
#: 由 cli 身份派生（不是 ROOT），供 read / browse / export 使用；
#: 写路径（open:// json://）不在这里发：更新源各自按最小权限派生自己的
#: token（见 pipeline/source.py 与 derive_pipeline_token）。
APP_PERMISSIONS = (
    "get://assets/**",
    "get://content/**",
    "url-bases://assets/**",
    "library://content/**",
    "get://config/**",
)

#: 占位符流水线的**专用身份**：只读内容 / 资源。占位符由 VFS 在读取章节时
#: 触发，不该借用 CLI 的管理身份 —— 它只需要把流水线跑起来所需的读权限
#: （写权限由写盘方在 pipeline 文件里另发的凭证提供）。
PLACEHOLDER_PERMISSIONS = (
    "get://assets/**",
    "get://content/**",
    "url-bases://assets/**",
    "library://content/**",
)


__all__ = ["APP_PERMISSIONS", "CLI_PERMISSIONS", "PLACEHOLDER_PERMISSIONS"]
