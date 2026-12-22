from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from core.exceptions import AppException, ErrorCode
from schemas.teacher_direct_grant import DirectGrant
from services.teacher_direct_grant import grant_direct


@pytest.mark.parametrize(("owner", "consumed", "code"), [
    (99, False, ErrorCode.FORBIDDEN), (5, True, ErrorCode.TEMPORARY_ITEM_CONSUMED),
])
async def test_temporary_item_must_belong_to_grantor_and_be_unused(owner, consumed, code):
    conn, cur = MagicMock(), AsyncMock()
    conn.cursor.return_value.__aenter__.return_value = cur
    conn.autocommit = AsyncMock()
    conn.rollback = AsyncMock()
    conn.commit = AsyncMock()
    cur.fetchone.side_effect = [
        {"year_id": 1},
        {"is_active": True, "is_temporary": True, "is_consumed": consumed, "created_by_teacher_id": owner},
    ]
    with pytest.raises(AppException) as error:
        await grant_direct(conn, SimpleNamespace(role="teacher", teachers_id=5),
                           DirectGrant(student_id=2, item_id=3, score=10), None)
    assert error.value.error_code == code
    assert not any("INSERT" in call.args[0] for call in cur.execute.await_args_list)
    conn.rollback.assert_awaited_once()
    conn.commit.assert_not_awaited()
