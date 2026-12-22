from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError

from core.exceptions import AppException, ErrorCode
from routers import teacher_batch_grant as route
from schemas.teacher_batch_grant import BatchGrant


def test_batch_accepts_documented_aliases_and_rejects_duplicate_students():
    payload = BatchGrant(studentIds=[12, 13], itemId=4, score=20, detail="활동")
    assert (payload.student_ids, payload.item_id, payload.content) == ([12, 13], 4, "활동")
    with pytest.raises(ValidationError):
        BatchGrant(student_ids=[12, 12], item_id=4, score=20)


async def test_partial_failure_continues_and_never_consumes_temporary_items(monkeypatch):
    grant = AsyncMock(side_effect=[None, AppException(ErrorCode.USER_NOT_FOUND), None])
    guard = AsyncMock()
    monkeypatch.setattr(route, "check_rate_limit", AsyncMock())
    monkeypatch.setattr(route, "academic_year", AsyncMock(return_value={"year_id": 1}))
    monkeypatch.setattr(route, "authorize_student_access", guard)
    monkeypatch.setattr(route, "grant_direct", grant)
    monkeypatch.setattr(route, "get_client_ip", lambda request: None)
    response = await route.teacher_batch_grant(
        BatchGrant(student_ids=[12, 13, 14], item_id=4, score=20), None,
        actor=SimpleNamespace(uuid="teacher", role="teacher"), conn=object(), redis=object(),
    )
    assert (response.data.registered_count, response.data.failed_student_ids) == (2, [13])
    assert response.data.failures[0].code == "USER_NOT_FOUND"
    assert guard.await_count == 3
    assert all(call.kwargs["allow_temporary"] is False for call in grant.await_args_list)
