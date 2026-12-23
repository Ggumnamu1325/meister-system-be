import logging
from datetime import UTC, date, datetime
from time import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from starlette.requests import Request

from core.exceptions import AppException, ErrorCode
from core.security import consume_download_ticket, create_download_ticket
from routers import accounts
from services import anomalies, operation_logs, partd_dates, partd_sessions, promotions

pytestmark = pytest.mark.security


@pytest.fixture
def actor():
    return SimpleNamespace(
        uuid="admin-test", role="admin", id="test", jti="session", iat=time() - 120, exp=int(time()) + 600
    )


@pytest.mark.parametrize("last", [None, "nan", "bad", "0"])
async def test_stream_idle_check_does_not_refresh_activity(redis_wrapper, actor, monkeypatch, last):
    cfg = SimpleNamespace(ADMIN_ALLOWED_IPS=[], SESSION_IDLE_TIMEOUT_MINUTES=1)
    monkeypatch.setattr(partd_sessions, "get_settings", lambda: cfg)
    key = "session_last_active:session"
    if last is not None:
        await redis_wrapper.setex(key, 300, last)
    assert not await partd_sessions.alive(actor, redis_wrapper, None)
    recent = str(time())
    await redis_wrapper.setex(key, 300, recent)
    assert await partd_sessions.alive(actor, redis_wrapper, None)
    assert await redis_wrapper.get(key) == recent


async def test_stream_rechecks_ip_policy(redis_wrapper, actor, monkeypatch):
    cfg = SimpleNamespace(ADMIN_ALLOWED_IPS=["127.0.0.1/32"], SESSION_IDLE_TIMEOUT_MINUTES=30)
    monkeypatch.setattr(partd_sessions, "get_settings", lambda: cfg)
    request = Request({"type": "http", "client": ("127.0.0.1", 1234), "headers": []})
    assert await partd_sessions.alive(actor, redis_wrapper, request)
    cfg.ADMIN_ALLOWED_IPS = ["192.0.2.1"]
    assert not await partd_sessions.alive(actor, redis_wrapper, request)
    actor.role = "teacher"
    assert await partd_sessions.alive(actor, redis_wrapper, request)


@pytest.mark.parametrize("revoked", [False, True])
async def test_export_requires_original_session_and_one_time_binding(redis_wrapper, actor, revoked):
    path = "exports/report.csv"
    ticket = await create_download_ticket(
        redis_wrapper, actor.uuid, actor.role, path, actor_id=actor.id, reason="STATS_EXPORT"
    )
    await partd_sessions.bind_export_session(redis_wrapper, ticket, actor)
    data = await consume_download_ticket(redis_wrapper, ticket, path)
    assert (data["actor_id"], data["reason"]) == (actor.id, "STATS_EXPORT")
    if revoked:
        await redis_wrapper.setex("user_token_revoked_at:admin-test", 60, str(time()))
    else:
        await partd_sessions.verify_export_session(redis_wrapper, ticket, data, None)
    with pytest.raises(AppException) as error:
        await partd_sessions.verify_export_session(redis_wrapper, ticket, data, None)
    assert error.value.error_code == ErrorCode.INVALID_DOWNLOAD_TICKET


@pytest.mark.parametrize("kind", ["TRANSFER_OUT", "DROP_OUT", "GRADUATE", "LEAVE", "PROMOTE"])
async def test_departure_revokes_access_and_refresh(redis_wrapper, kind):
    cur = AsyncMock()
    await redis_wrapper.sadd("user_refresh_jtis:s", "r")
    await redis_wrapper.setex("refresh_token:s:r", 60, "ok")
    leaving = kind in {"TRANSFER_OUT", "DROP_OUT"}
    assert await promotions.deactivate_departing_student(cur, redis_wrapper, "s", kind) is leaving
    assert bool(await redis_wrapper.get("user_token_revoked_at:s")) is leaving
    assert (await redis_wrapper.get("refresh_token:s:r") is None) is leaving
    if leaving:
        cur.execute.assert_awaited_once_with("UPDATE users SET is_deleted=TRUE WHERE uuid=%s AND role=0", ("s",))
    else:
        cur.execute.assert_not_awaited()


@pytest.mark.parametrize(
    "route", ["graduates", "users", "deactivate", "restore", "list_invitations", "revoke_invitation"]
)
async def test_admin_limit_before_database(route, actor, monkeypatch):
    throttle = AsyncMock(side_effect=AppException(ErrorCode.RATE_LIMIT_EXCEEDED))
    monkeypatch.setattr(accounts, "throttle", throttle)
    kwargs = {
        "deactivate": {"user_uuid": None, "body": None},
        "restore": {"user_uuid": None},
        "revoke_invitation": {"code": "test"},
    }
    with pytest.raises(AppException) as error:
        await getattr(accounts, route)(request=None, actor=actor, redis=None, **kwargs.get(route, {}))
    assert error.value.error_code == ErrorCode.RATE_LIMIT_EXCEEDED
    throttle.assert_awaited_once()


async def test_anomaly_query_rejects_incomplete_report(monkeypatch):
    monkeypatch.setattr(anomalies, "MAX_ROWS", 1)
    cur = AsyncMock()
    cur.fetchall.return_value = [{}, {}]
    with pytest.raises(AppException) as error:
        await anomalies.audit(cur, 1, None)
    assert error.value.error_code == ErrorCode.VALIDATION_ERROR
    assert cur.execute.await_args.args[1][-1] == 2


def test_kst_midnight(monkeypatch):
    class Clock:
        @staticmethod
        def now(tz):
            return datetime(2026, 12, 31, 15, tzinfo=UTC).astimezone(tz)

    monkeypatch.setattr(partd_dates, "datetime", Clock)
    assert partd_dates.kst_today() == date(2027, 1, 1)


def test_log_protection_registered_once():
    operation_logs.protect_request_logs()
    operation_logs.protect_request_logs()
    for logger in ("httpx", "uvicorn.access", "meister.middleware"):
        assert sum(isinstance(f, operation_logs.OperationLogFilter) for f in logging.getLogger(logger).filters) == 1


async def test_batch_forwards_request_to_import_audit(monkeypatch, actor, redis_wrapper):
    from contextlib import nullcontext

    from schemas.tasks import ExcelTask
    from services import tasks

    request = Request({"type": "http", "client": ("192.0.2.9", 1234), "headers": []})
    body = ExcelTask(task_type="EXCEL_UPLOAD", payload={"preview_token": "a" * 64})
    confirm = AsyncMock(return_value=SimpleNamespace(applied_count=1))
    monkeypatch.setattr(tasks, "plan_database", lambda: nullcontext("db"))
    monkeypatch.setattr(tasks.volunteer_imports, "confirm", confirm)
    assert await tasks.execute(actor, redis_wrapper, "192.0.2.9", body, None, request=request) == 1
    confirm.assert_awaited_once_with("db", actor, body.payload, redis_wrapper, request=request)
