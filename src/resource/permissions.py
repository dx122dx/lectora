# -*- coding: utf-8 -*-
"""CLI 身份的默认权限集合。

权限串是 URI 通配符（与 ``SecurityManager.check`` 同一套语义）；这里只定义
「进程所有者」与「只读展示」两种身份的能力集合，签发逻辑在
:mod:`src.core.session`。
"""

#: CLI 的**管理身份**权限：CLI 是进程所有者，要覆盖任意源 / 脚本 / 导出模块
#: 声明的权限（source_permissions 来自插件模块，无法在签发时枚举），因此能力
#: 与 ROOT 等价；区别在身份（runtime、prefix=cli、不落盘、可吊销）。
#: ROOT 只用于派生它（见 :attr:`src.core.session.Session.cli_token`），命令层
#: 不再直接使用 ROOT。
CLI_PERMISSIONS = ("*://**",)

#: CLI 的**只读身份**权限：读内容 / 读资源 / 展开 base / 查配置 / 视图。
#: 由 ``Session.cli_token`` 派生（不是 ROOT），供 read / browse / export 使用；
#: 写路径（open:// json://）不在这里发：更新源与占位符流水线各自按最小权限
#: 从 cli token 派生自己的 token（见 pipeline/source.py 与
#: derive_pipeline_token）。
APP_PERMISSIONS = (
    "get://assets/**",
    "get://content/**",
    "url-bases://assets/**",
    "library://content/**",
    "get://config/**",
)


__all__ = ["APP_PERMISSIONS", "CLI_PERMISSIONS"]
