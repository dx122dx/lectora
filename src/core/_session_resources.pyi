# 由 tools/gen_session_stub.py 生成，勿手改。
from __future__ import annotations

from ..resource.uri import UriRegistry
from ..security import SecurityManager
from ..task import TaskManager


class SessionResources:
    security: SecurityManager
    uri_registry: UriRegistry
    tasks: TaskManager
