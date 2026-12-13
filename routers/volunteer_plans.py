"""Part C 봉사 사전 계획서 HTTP/RBAC 계층."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Form, Path, Query, Request
from fastapi.security import HTTPAuthorizationCredentials

from core.authorization import (
    Actor,
    authorize_student_access,
    get_current_user,
    http_bearer,
    require_roles,
    require_student,
)
from core.circuit_breaker import StrictRedisWrapper
from core.database import get_db, get_redis
from core.pagination import PaginationParams, build_page_metadata
from core.security import check_rate_limit
from schemas.common import SrFormat
from schemas.volunteer_plans import (
    PlanCreate,
    PlanDeleted,
    PlanList,
    PlanReview,
    PlanStatus,
    PlanUpdate,
    PlanView,
)
from services import volunteer_plans as service
from services.volunteer_db import PlanDatabase, plan_database

volunteer_plans_router = APIRouter(prefix="/volunteer/plans", tags=["Part C - Volunteer & Points"])
Db = Annotated[Any, Depends(get_db)]
Redis = Annotated[StrictRedisWrapper, Depends(get_redis)]
PlanId = Annotated[int, Path(ge=1, le=2147483647)]


def get_plan_database() -> PlanDatabase:
    return plan_database


async def require_plan_submitter(
    request: Request,
    redis: Redis,
    database: Annotated[PlanDatabase, Depends(get_plan_database)],
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(http_bearer)],
) -> Actor:
    async with database() as conn:
        actor = await get_current_user(request=request, credentials=credentials, conn=conn, redis=redis)
        return await require_student(actor=actor)


async def _limit(actor: Actor, redis: StrictRedisWrapper, *, write: bool = False) -> None:
    # 경로/토큰별 한도가 아니므로 6개 경로를 번갈아 호출해도 예산을 공유합니다.
    await check_rate_limit(redis, f"rl:volunteer:requests:{actor.uuid}", limit=60, window_seconds=60)
    if write:
        await check_rate_limit(redis, f"rl:volunteer:writes:{actor.uuid}", limit=20, window_seconds=60)


def _authorizer(conn: Any, actor: Actor, request: Request):
    async def check(student_id: int, year_id: int) -> int:
        return await authorize_student_access(
            actor.model_copy(update={"year_id": None}),
            student_id,
            conn,
            year_id=year_id,
            request=request,
        )

    return check


@volunteer_plans_router.post("", status_code=201, response_model=SrFormat[PlanView])
async def create_plan(
    request: Request,
    actor: Annotated[Actor, Depends(require_plan_submitter)],
    database: Annotated[PlanDatabase, Depends(get_plan_database)],
    redis: Redis,
    payload: Annotated[PlanCreate, Form(media_type="multipart/form-data")],
) -> SrFormat[PlanView]:
    await _limit(actor, redis, write=True)
    data = await service.create_plan(database, actor, payload, redis, request=request)
    return SrFormat[PlanView].ok(data=data, status_code=201, message="봉사활동 사전 계획서가 제출되었습니다.")


@volunteer_plans_router.get("", response_model=SrFormat[PlanList])
async def list_plans(
    request: Request,
    actor: Annotated[Actor, Depends(require_roles("student", "teacher", "admin"))],
    conn: Db,
    redis: Redis,
    student_id: Annotated[int | None, Query(ge=1, le=2147483647)] = None,
    status: Annotated[PlanStatus | None, Query()] = None,
    year: Annotated[int | None, Query(ge=1900, le=9998)] = None,
    page: Annotated[int, Query(ge=1, le=10000)] = 1,
    size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> SrFormat[PlanList]:
    await _limit(actor, redis)
    paging = PaginationParams(page=page, size=size)
    data = await service.list_plans(
        conn, actor, paging, student_id=student_id, status=status, year=year, request=request
    )
    return SrFormat[PlanList].ok(data=data, metadata=build_page_metadata(page, size, data.total))


@volunteer_plans_router.get("/{plan_id}", response_model=SrFormat[PlanView])
async def get_plan(
    request: Request,
    plan_id: PlanId,
    actor: Annotated[Actor, Depends(require_roles("student", "teacher", "admin"))],
    conn: Db,
    redis: Redis,
) -> SrFormat[PlanView]:
    await _limit(actor, redis)
    return SrFormat[PlanView].ok(
        data=await service.get_plan(conn, actor, plan_id, authorizer=_authorizer(conn, actor, request), request=request)
    )


@volunteer_plans_router.patch("/{plan_id}", response_model=SrFormat[PlanView])
async def update_plan(
    request: Request,
    plan_id: PlanId,
    payload: PlanUpdate,
    actor: Annotated[Actor, Depends(require_roles("student"))],
    conn: Db,
    redis: Redis,
) -> SrFormat[PlanView]:
    await _limit(actor, redis, write=True)
    data = await service.mutate_plan(
        conn,
        actor,
        plan_id,
        version=payload.version,
        update=payload,
        authorizer=_authorizer(conn, actor, request),
        request=request,
    )
    return SrFormat[PlanView].ok(data=data, message="사전 계획서가 수정되었습니다.")


@volunteer_plans_router.delete("/{plan_id}", response_model=SrFormat[PlanDeleted])
async def delete_plan(
    request: Request,
    plan_id: PlanId,
    actor: Annotated[Actor, Depends(require_roles("student", "admin"))],
    conn: Db,
    redis: Redis,
    version: Annotated[int, Query(ge=1, le=2147483647)],
) -> SrFormat[PlanDeleted]:
    await _limit(actor, redis, write=True)
    data = await service.mutate_plan(
        conn,
        actor,
        plan_id,
        version=version,
        delete=True,
        authorizer=_authorizer(conn, actor, request),
        request=request,
    )
    return SrFormat[PlanDeleted].ok(data=data, message="사전 계획서가 취소/삭제되었습니다.")


@volunteer_plans_router.patch("/{plan_id}/review", response_model=SrFormat[PlanView])
async def review_plan(
    request: Request,
    plan_id: PlanId,
    payload: PlanReview,
    actor: Annotated[Actor, Depends(require_roles("teacher", "admin"))],
    conn: Db,
    redis: Redis,
) -> SrFormat[PlanView]:
    await _limit(actor, redis, write=True)
    data = await service.mutate_plan(
        conn,
        actor,
        plan_id,
        version=payload.version,
        review=payload,
        authorizer=_authorizer(conn, actor, request),
        request=request,
    )
    return SrFormat[PlanView].ok(data=data, message="봉사 사전 계획서가 심사되었습니다.")
