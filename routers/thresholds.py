from typing import Any

from fastapi import APIRouter, Depends

from core.authorization import Actor, require_roles
from core.database import get_db
from schemas.common import SrFormat
from schemas.thresholds import Grade, Threshold, ThresholdBatch, Year
from services import thresholds as threshold_service

router = APIRouter(tags=["Part B - Criteria"])


@router.get("/criteria/grade-thresholds")
async def thresholds(
    year: Year | None = None,
    grade: Grade | None = None,
    actor: Actor = Depends(require_roles("student", "teacher", "admin")),
    conn: Any = Depends(get_db),
) -> SrFormat[list[Threshold]]:
    return SrFormat.ok(
        data=await threshold_service.threshold_views(conn, year, grade), message="동적 등급 급간 기준을 조회했습니다."
    )


@router.put("/criteria/grade-thresholds")
async def save(body: ThresholdBatch, actor: Actor = Depends(require_roles("admin")), conn: Any = Depends(get_db)):
    return SrFormat.ok(
        data=await threshold_service.save_thresholds(conn, actor, body), message="동적 등급 급간 기준이 저장되었습니다."
    )


@router.delete("/criteria/grade-thresholds/{area_id}")
async def remove(
    area_id: int, year: Year, grade: Grade, actor: Actor = Depends(require_roles("admin")), conn: Any = Depends(get_db)
):
    return SrFormat.ok(
        data=await threshold_service.remove_threshold(conn, actor, year, grade, area_id),
        message="학년별 급간을 삭제했습니다.",
    )
