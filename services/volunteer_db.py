"""파일 I/O 동안 커넥션을 반환하기 위한 동결 get_db 수명 어댑터."""

from collections.abc import Callable
from contextlib import AbstractAsyncContextManager, aclosing, asynccontextmanager
from dataclasses import dataclass
from typing import Any

from core.database import get_db

PlanDatabase = Callable[[], AbstractAsyncContextManager[Any]]


def get_plan_database() -> PlanDatabase:
    return plan_database


@asynccontextmanager
async def plan_database():
    async with aclosing(get_db()) as stream:
        yield await anext(stream)


@dataclass
class PlanTransactionOutcome:
    # COMMIT 시작 후에는 확인 응답 유무와 관계없이 파괴적 보상을 하지 않습니다.
    rollback_confirmed: bool = False


@asynccontextmanager
async def plan_transaction(conn: Any, outcome: PlanTransactionOutcome | None = None):
    await conn.autocommit(False)
    commit_started = False
    try:
        yield
        commit_started = True
        await conn.commit()
    except BaseException:
        await conn.rollback()
        if outcome is not None and not commit_started:
            outcome.rollback_confirmed = True
        raise
    finally:
        await conn.autocommit(True)
