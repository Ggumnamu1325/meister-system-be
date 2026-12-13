from unittest.mock import AsyncMock

import pytest

from core.exceptions import AppException, ErrorCode
from services.criteria_seed import seed


async def test_no_overwrite():
    cur = AsyncMock()
    cur.fetchone.return_value = {"area_id": 1}
    with pytest.raises(AppException) as exc:
        await seed(cur, 1)
    assert exc.value.error_code == ErrorCode.CONFLICT
    cur.executemany.assert_not_awaited()


async def test_existing_policy_is_not_overwritten():
    cur = AsyncMock()
    cur.fetchone.side_effect = [None, {"policy_id": 1}]
    with pytest.raises(AppException) as exc:
        await seed(cur, 1)
    assert exc.value.error_code == ErrorCode.CONFLICT
    cur.executemany.assert_not_awaited()


async def test_incomplete_seed_rejected():
    cur = AsyncMock()
    cur.fetchone.return_value = None
    cur.fetchall.return_value = []
    with pytest.raises(AppException) as exc:
        await seed(cur, 1)
    assert exc.value.error_code == ErrorCode.VALIDATION_ERROR
