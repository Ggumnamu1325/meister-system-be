from typing import Any

from fastapi import APIRouter, Depends

from core.authorization import Actor, require_roles
from core.database import get_db
from schemas.common import SrFormat
from schemas.criteria_copy import CopyResult, Year
from services.calculator import copy_criteria_from_year

router = APIRouter(tags=["Part B - Criteria"])


@router.post("/years/{target_year}/copy-from/{source_year}")
async def copy(
    target_year: Year, source_year: Year, actor: Actor = Depends(require_roles("admin")), conn: Any = Depends(get_db)
) -> SrFormat[CopyResult]:
    counts = await copy_criteria_from_year(conn, source_year, target_year, actor.uuid)
    return SrFormat.ok(
        data=CopyResult(**{k: counts[k] for k in CopyResult.model_fields}), message="평가 기준을 복제했습니다."
    )
