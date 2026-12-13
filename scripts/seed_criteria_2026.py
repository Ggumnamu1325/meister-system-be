"""기존 빈 2026학년도에만 적용. python -m scripts.seed_criteria_2026"""

import asyncio

from core.database import close_db_pool, init_db_pool
from services.criteria import lock_year, seed, transaction


async def main():
    pool = await init_db_pool()
    try:
        async with pool.acquire() as conn, transaction(conn, None, "SEED_CRITERIA", 2026) as cur:
            await seed(cur, await lock_year(cur, 2026))
    finally:
        await close_db_pool()


if __name__ == "__main__":
    asyncio.run(main())
