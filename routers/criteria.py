"""Part B 학년도 및 등급 급간."""

from typing import Any

from fastapi import APIRouter, Depends

from core.authorization import Actor, require_roles
from core.database import get_db
from schemas.common import SrFormat
from schemas.criteria import ChangeYear, CopyResult, Grade, NewYear, Threshold, ThresholdBatch, Year, YearView
from services import criteria
from services.calculator import copy_criteria_from_year

router = APIRouter(tags=["Part B - Criteria"])


@router.get("/years")
async def years(
    actor: Actor = Depends(require_roles("student", "teacher", "admin")), conn: Any = Depends(get_db)
) -> SrFormat[list[YearView]]:
    return SrFormat.ok(data=await criteria.years(conn), message="학년도 목록을 조회했습니다.")


@router.post("/years", status_code=201)
async def create(
    body: NewYear, actor: Actor = Depends(require_roles("admin")), conn: Any = Depends(get_db)
) -> SrFormat[NewYear]:
    return SrFormat.ok(
        data=await criteria.create_year(conn, actor, body), status_code=201, message="신규 학년도가 생성되었습니다."
    )


@router.patch("/years/{year}")
async def change(
    year: Year, body: ChangeYear, actor: Actor = Depends(require_roles("admin")), conn: Any = Depends(get_db)
):
    return SrFormat.ok(
        data=await criteria.change_year(conn, actor, year, body), message="학년도 운영 상태가 변경되었습니다."
    )


@router.post("/years/{target_year}/copy-from/{source_year}")
async def copy(
    target_year: Year, source_year: Year, actor: Actor = Depends(require_roles("admin")), conn: Any = Depends(get_db)
) -> SrFormat[CopyResult]:
    counts = await copy_criteria_from_year(conn, source_year, target_year, actor.uuid)
    return SrFormat.ok(
        data=CopyResult(**{k: counts[k] for k in CopyResult.model_fields}), message="평가 기준을 복제했습니다."
    )


@router.get("/criteria/grade-thresholds")
async def thresholds(
    year: Year | None = None,
    grade: Grade | None = None,
    actor: Actor = Depends(require_roles("student", "teacher", "admin")),
    conn: Any = Depends(get_db),
) -> SrFormat[list[Threshold]]:
    return SrFormat.ok(
        data=await criteria.threshold_views(conn, year, grade), message="동적 등급 급간 기준을 조회했습니다."
    )


@router.put("/criteria/grade-thresholds")
async def save(body: ThresholdBatch, actor: Actor = Depends(require_roles("admin")), conn: Any = Depends(get_db)):
    return SrFormat.ok(
        data=await criteria.save_thresholds(conn, actor, body), message="동적 등급 급간 기준이 저장되었습니다."
    )


@router.delete("/criteria/grade-thresholds/{area_id}")
async def remove(
    area_id: int, year: Year, grade: Grade, actor: Actor = Depends(require_roles("admin")), conn: Any = Depends(get_db)
):
    return SrFormat.ok(
        data=await criteria.remove_threshold(conn, actor, year, grade, area_id), message="학년별 급간을 삭제했습니다."
    )
