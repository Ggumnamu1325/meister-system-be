import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest

from services.calculator import copy_criteria_from_year


@pytest.mark.security
@pytest.mark.parametrize("source,target", [(2025, 2026), (2026, 2025)])
async def test_lock_order_and_cancelled_copy_rolls_back(source, target):
    conn = MagicMock()
    conn.autocommit, conn.commit, conn.rollback = AsyncMock(), AsyncMock(), AsyncMock()
    cur = MagicMock()
    cur.execute = AsyncMock(side_effect=[None, None, asyncio.CancelledError()])
    cur.fetchone = AsyncMock(
        side_effect=[{"year_id": 1, "status": "GRACE_PERIOD"}, {"year_id": 2, "status": "GRACE_PERIOD"}]
    )
    conn.cursor.return_value.__aenter__ = AsyncMock(return_value=cur)
    conn.cursor.return_value.__aexit__ = AsyncMock(return_value=False)
    with pytest.raises(asyncio.CancelledError):
        await copy_criteria_from_year(conn, source, target)
    calls = cur.execute.await_args_list
    assert [calls[0].args[1][0], calls[1].args[1][0]] == sorted([source, target])
    for call in calls[:2]:
        assert ("FOR SHARE" if call.args[1][0] == source else "FOR UPDATE") in call.args[0]
    conn.rollback.assert_awaited_once()
    conn.commit.assert_not_awaited()
    conn.autocommit.assert_awaited_with(True)
