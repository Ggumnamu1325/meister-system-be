from typing import Any

from fastapi import APIRouter, Depends, Path, Query, Request

from core.authorization import Actor, authorize_student_access, require_roles
from core.database import get_db
from schemas.common import SrFormat
from services.student_annual_status import load_annual_status, resolve_annual_year

router = APIRouter(tags=["Part B - Students"])


@router.get("/students/{student_id}/certification-status")
async def get_annual_status(
    request: Request,
    student_id: int = Path(ge=1, le=2147483647),
    year: int | None = Query(default=None, ge=1, le=9999),
    actor: Actor = Depends(require_roles("student", "teacher", "admin")),
    conn: Any = Depends(get_db),
) -> SrFormat[dict[str, Any]]:
    year = await resolve_annual_year(conn, year)
    await authorize_student_access(actor, student_id, conn, year=year, request=request)
    return SrFormat.ok(data=await load_annual_status(conn, student_id, year),
                       message="당해 학년도 인증 현황을 조회했습니다.")
