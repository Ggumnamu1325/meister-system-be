"""Short-lived, audited database operations shared by the administration endpoints."""

from contextlib import asynccontextmanager
from typing import Any

from asyncmy.cursors import DictCursor
from asyncmy.errors import MySQLError
from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials

from core.audit import record_audit_log
from core.authorization import Actor, _require_access_credentials, get_current_user, require_roles
from core.database import get_redis
from core.exceptions import AppException, ErrorCode
from core.security import check_rate_limit
from services.volunteer_db import plan_database, plan_transaction


async def get_current_operator(
    request: Request,
    credentials: HTTPAuthorizationCredentials = Depends(_require_access_credentials),
    redis: Any = Depends(get_redis),
) -> Actor:
    async with plan_database() as conn:
        return await get_current_user(request=request, credentials=credentials, conn=conn, redis=redis)


def require_operator(*roles):
    check = require_roles(*roles)

    async def authorized(actor: Actor = Depends(get_current_operator)) -> Actor:
        return await check(actor=actor)

    return authorized


require_manager = require_operator("admin")
require_school_staff = require_operator("admin", "teacher")
require_pupil = require_operator("student")
require_educator = require_operator("teacher")


async def throttle(request: Request, actor: Actor, redis, limit=10):
    route = request.scope["route"].name
    await check_rate_limit(redis, f"rl:{route}:{actor.uuid}", limit=limit, window_seconds=60)


@asynccontextmanager
async def operation(actor, ip, action, kind, target=None, details=None):
    try:
        async with plan_database() as conn, plan_transaction(conn), conn.cursor(cursor=DictCursor) as cur:
            yield conn, cur
            await record_audit_log(
                conn,
                actor=actor,
                action_type=action,
                target_type=kind,
                target_id=target,
                ip_address=ip,
                details=details,
                raise_on_error=True,
            )
    except AppException as exc:
        if exc.error_code == ErrorCode.FORBIDDEN_CLASS_ACCESS:
            async with plan_database() as log_conn, plan_transaction(log_conn):
                await record_audit_log(
                    log_conn,
                    actor=actor,
                    action_type="CLASS_SCOPE_VIOLATION",
                    target_type=kind,
                    target_id=target,
                    details={"operation": action},
                    ip_address=ip,
                    raise_on_error=True,
                )
        raise
    except MySQLError as exc:
        if exc.args and exc.args[0] == 1062:
            raise AppException(ErrorCode.CONFLICT) from exc
        raise AppException(ErrorCode.SERVICE_UNAVAILABLE) from exc


async def school_year(cur, year=None, *, write=False):
    if write:
        await cur.execute("SELECT year_id,year,status FROM academic_years WHERE year=%s FOR UPDATE", (year,))
    elif year is None:
        await cur.execute("SELECT year_id,year,status FROM academic_years WHERE status='ACTIVE'")
    else:
        await cur.execute("SELECT year_id,year,status FROM academic_years WHERE year=%s", (year,))
    row = await cur.fetchone()
    if not row:
        raise AppException(ErrorCode.NOT_FOUND, "학년도를 찾을 수 없습니다.")
    if write and row["status"] != "ACTIVE":
        raise AppException(ErrorCode.INACTIVE_YEAR)
    return row
