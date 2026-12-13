"""기존 빈 2026학년도에만 적용. python -m scripts.seed_criteria_2026"""

import asyncio
from contextlib import asynccontextmanager

from asyncmy.cursors import DictCursor
from asyncmy.errors import IntegrityError

from core.audit import write_audit_log
from core.database import close_db_pool, init_db_pool
from core.exceptions import AppException, ErrorCode
from services.criteria_seed import seed


@asynccontextmanager
async def transaction(conn, actor, action, year):
    await conn.autocommit(False)
    try:
        async with conn.cursor(cursor=DictCursor) as cur:
            yield cur
        await write_audit_log(
            conn,
            actor_uuid=actor.uuid if actor else None,
            actor_role=actor.role if actor else "system",
            action_type=action,
            target_type="academic_years",
            target_id=year,
            raise_on_error=True,
        )
        await conn.commit()
    except IntegrityError as exc:
        await conn.rollback()
        if exc.args[0] == 1062:
            raise AppException(ErrorCode.CONFLICT, "학년도 또는 활성 연도가 중복됩니다.") from exc
        raise
    except BaseException:
        await conn.rollback()
        raise
    finally:
        await conn.autocommit(True)


async def lock_year(cur, year):
    await cur.execute("SELECT year_id,status FROM academic_years WHERE year=%s FOR UPDATE", (year,))
    row = await cur.fetchone()
    if not row:
        raise AppException(ErrorCode.NOT_FOUND)
    if row["status"] == "CLOSED":
        raise AppException(ErrorCode.INACTIVE_YEAR)
    return row["year_id"]


async def main():
    pool = await init_db_pool()
    try:
        async with pool.acquire() as conn, transaction(conn, None, "SEED_CRITERIA", 2026) as cur:
            await seed(cur, await lock_year(cur, 2026))
    finally:
        await close_db_pool()


if __name__ == "__main__":
    asyncio.run(main())
