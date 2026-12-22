from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, Request

from core.authorization import Actor, authorize_student_access, require_roles
from core.circuit_breaker import StrictRedisWrapper
from core.database import get_db, get_redis
from core.exceptions import AppException, ErrorCode
from core.security import check_rate_limit, get_client_ip
from schemas.common import KST, SrFormat
from schemas.teacher_batch_grant import BatchGrant, BatchGrantFailure, BatchGrantView
from schemas.teacher_direct_grant import DirectGrant
from services.partc_scope import academic_year
from services.teacher_direct_grant import grant_direct
from services.volunteer_record_validation import semester_for

router = APIRouter(tags=["Part B - Submissions"])

ROW_ERRORS = {
    ErrorCode.USER_NOT_FOUND, ErrorCode.VALIDATION_ERROR, ErrorCode.EVALUATION_PERIOD_CLOSED,
}


@router.post("/submissions/batch")
async def teacher_batch_grant(
    body: BatchGrant,
    request: Request,
    actor: Actor = Depends(require_roles("teacher")),
    conn: Any = Depends(get_db),
    redis: StrictRedisWrapper = Depends(get_redis),
) -> SrFormat[BatchGrantView]:
    await check_rate_limit(redis, f"rl:teacher-batch-grant:{actor.uuid}", limit=10, window_seconds=60)
    year = await academic_year(conn)
    if body.activity_date is not None:
        if body.activity_date > datetime.now(KST).date():
            raise AppException(ErrorCode.VALIDATION_ERROR, "미래 활동일은 지정할 수 없습니다.")
        semester_for(body.activity_date, year["year"])
    failures = []
    for student_id in body.student_ids:
        try:
            await authorize_student_access(actor, student_id, conn, action="teacher_direct_grant", request=request)
            await grant_direct(
                conn, actor, DirectGrant(student_id=student_id, item_id=body.item_id, score=body.score,
                                         content=body.content),
                get_client_ip(request), activity_date=body.activity_date, comment=body.comment,
                allow_temporary=False, expected_year_id=year["year_id"],
            )
        except AppException as exc:
            if exc.error_code not in ROW_ERRORS:
                raise
            failures.append(BatchGrantFailure(student_id=student_id, code=exc.error_code.value))
    result = BatchGrantView(
        registered_count=len(body.student_ids) - len(failures), failed_count=len(failures),
        failed_student_ids=[failure.student_id for failure in failures], failures=failures,
    )
    return SrFormat.ok(data=result, message="다중 학생 실적 등록을 처리했습니다.")
