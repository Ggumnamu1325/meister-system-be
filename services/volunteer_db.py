"""파일 I/O 동안 커넥션을 반환하기 위한 동결 get_db 수명 어댑터."""

from collections.abc import Callable
from contextlib import AbstractAsyncContextManager, aclosing, asynccontextmanager
from typing import Any

from core.database import get_db

PlanDatabase = Callable[[], AbstractAsyncContextManager[Any]]


@asynccontextmanager
async def plan_database():
    async with aclosing(get_db()) as stream:
        yield await anext(stream)
