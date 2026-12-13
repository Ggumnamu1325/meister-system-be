from typing import Any

from fastapi import APIRouter, Depends, Request

from core.authorization import Actor, require_roles
from core.database import get_db
from core.security import get_client_ip
from schemas.common import SrFormat
from schemas.years import ChangedYear, ChangeYear, NewYear, Year, YearView
from services import years as year_service

router = APIRouter(tags=["Part B - Criteria"])


@router.get("/years")
async def years(
    actor: Actor = Depends(require_roles("student", "teacher", "admin")), conn: Any = Depends(get_db)
) -> SrFormat[list[YearView]]:
    return SrFormat.ok(data=await year_service.years(conn), message="학년도 목록을 조회했습니다.")


@router.post("/years", status_code=201)
async def create(
    body: NewYear, request: Request, actor: Actor = Depends(require_roles("admin")), conn: Any = Depends(get_db)
) -> SrFormat[NewYear]:
    return SrFormat.ok(
        data=await year_service.create_year(conn, actor, body, get_client_ip(request)),
        status_code=201,
        message="신규 학년도가 생성되었습니다.",
    )


@router.patch("/years/{year}")
async def change(
    year: Year,
    body: ChangeYear,
    request: Request,
    actor: Actor = Depends(require_roles("admin")),
    conn: Any = Depends(get_db),
) -> SrFormat[ChangedYear]:
    return SrFormat.ok(
        data=ChangedYear(**await year_service.change_year(conn, actor, year, body, get_client_ip(request))),
        message="학년도 운영 상태가 변경되었습니다.",
    )
