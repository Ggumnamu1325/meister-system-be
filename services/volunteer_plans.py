"""VOL-01~06: 소유권/학급 격리, 트랜잭션, 감사 로그 및 버전 갱신."""

from contextlib import asynccontextmanager
from datetime import date
from typing import Any

from asyncmy.cursors import DictCursor

from core.audit import write_audit_log
from core.authorization import Actor, authenticate_bearer_token, authorize_student_access, resolve_teacher_scope
from core.circuit_breaker import StrictRedisWrapper
from core.exceptions import AppException, ErrorCode
from core.optimistic_lock import assert_optimistic_lock
from core.pagination import PaginationParams
from schemas.volunteer_plans import PlanCreate, PlanDeleted, PlanList, PlanReview, PlanUpdate, PlanView
from services.volunteer_db import PlanDatabase
from services.volunteer_uploads import discard_plan_attachment, save_plan_attachment
from services.volunteer_validation import validate_plan_hours


@asynccontextmanager
async def _transaction(conn: Any):
    await conn.autocommit(False)
    try:
        yield
        await conn.commit()
    except BaseException:
        await conn.rollback()
        raise
    finally:
        await conn.autocommit(True)


async def _audit(conn: Any, actor: Actor, action: str, plan_id: int | None = None) -> None:
    await write_audit_log(
        conn,
        actor_uuid=actor.uuid,
        actor_role=actor.role,
        action_type=action,
        target_type="VOLUNTEER_PLAN",
        target_id=plan_id,
        raise_on_error=True,
    )


async def _fetch(conn: Any, plan_id: int, *, lock: bool = False) -> dict:
    async with conn.cursor(cursor=DictCursor) as cur:
        # 정적 쿼리 2종: 동적 SQL 보간을 사용하지 않습니다.
        if lock:
            await cur.execute(
                """SELECT plan_id, student_id, year_id, title, location_type, category,
                   organization, start_date, end_date, estimated_hours, is_holiday,
                   has_no_classes, special_reason, plan_content, file_path,
                   status, review_comment, reviewed_at, version, created_at, updated_at
                   FROM volunteer_plans WHERE plan_id = %s AND is_deleted = FALSE FOR UPDATE""",
                (plan_id,),
            )
        else:
            await cur.execute(
                """SELECT plan_id, student_id, year_id, title, location_type, category,
                   organization, start_date, end_date, estimated_hours, is_holiday,
                   has_no_classes, special_reason, plan_content, file_path,
                   status, review_comment, reviewed_at, version, created_at, updated_at
                   FROM volunteer_plans WHERE plan_id = %s AND is_deleted = FALSE""",
                (plan_id,),
            )
        row = await cur.fetchone()
    if row is None:
        raise AppException(ErrorCode.NOT_FOUND)
    return row


async def authorize_plan(conn: Any, actor: Actor, plan_id: int) -> dict:
    row = await _fetch(conn, plan_id)
    await authorize_student_access(actor, row["student_id"], conn, year_id=row["year_id"])
    return row


def _view(row: dict) -> PlanView:
    return PlanView.model_validate(
        {
            **{key: value for key, value in row.items() if key in PlanView.model_fields},
            "has_attachment": bool(row.get("file_path")),
            "attachment_path": row.get("file_path"),
        }
    )


def _validate(row: dict) -> None:
    validate_plan_hours(
        start_date=row["start_date"],
        end_date=row["end_date"],
        hours=row["estimated_hours"],
        is_holiday=bool(row["is_holiday"]),
        has_no_classes=bool(row["has_no_classes"]),
        special_reason=row.get("special_reason"),
        category=row["category"],
    )


async def _active_year(conn: Any, year_id: int | None = None, *, lock: bool = True) -> dict:
    async with conn.cursor(cursor=DictCursor) as cur:
        if lock:
            await cur.execute(
                """SELECT year_id, year FROM academic_years
                   WHERE status = 'ACTIVE' AND (%s IS NULL OR year_id = %s) FOR SHARE""",
                (year_id, year_id),
            )
        else:
            await cur.execute(
                """SELECT year_id, year FROM academic_years
                   WHERE status = 'ACTIVE' AND (%s IS NULL OR year_id = %s)""",
                (year_id, year_id),
            )
        rows = await cur.fetchall()
    if len(rows) != 1:
        raise AppException(ErrorCode.INACTIVE_YEAR)
    return rows[0]


async def _eligible_student(conn: Any, student_id: int, year_id: int) -> None:
    async with conn.cursor(cursor=DictCursor) as cur:
        await cur.execute(
            """SELECT s.student_id FROM students s
               JOIN student_academic_records sar ON sar.student_id = s.student_id
               WHERE s.student_id = %s AND sar.year_id = %s
               AND s.enrollment_status IN ('ENROLLED', 'RETAINED')
               AND sar.record_status IN ('ACTIVE', 'RETAINED', 'TRANSFERRED_IN')
               AND COALESCE(s.is_deleted, FALSE) = FALSE FOR SHARE""",
            (student_id, year_id),
        )
        if await cur.fetchone() is None:
            raise AppException(ErrorCode.FORBIDDEN)


async def create_plan(database: PlanDatabase, actor: Actor, payload: PlanCreate, redis: StrictRedisWrapper) -> PlanView:
    if actor.role != "student" or actor.student_id is None:
        raise AppException(ErrorCode.FORBIDDEN)
    _validate(payload.model_dump())
    # 사전 검사도 비잠금 SELECT이며, 파일 처리 전 커넥션을 반환합니다.
    async with database() as conn:
        await authorize_student_access(actor, actor.student_id, conn, action="student_submit")
        expected_year = await _active_year(conn, lock=False)
    school_year = int(expected_year["year"])
    if not date(school_year, 3, 1) <= payload.start_date <= payload.end_date < date(school_year + 1, 3, 1):
        raise AppException(ErrorCode.VALIDATION_ERROR, "활동 기간은 활성 학년도 안에 있어야 합니다.")
    saved = None
    try:
        if payload.file is not None:
            saved = await save_plan_attachment(payload.file, actor, redis)
        async with database() as conn:
            # 긴 파일 처리 중 세션이 폐기되거나 역할이 바뀌었을 수 있습니다.
            # Redis 및 인증 DB 재조회도 쓰기 트랜잭션 시작 전에 끝냅니다.
            if actor.token:
                actor = await authenticate_bearer_token(token=actor.token, conn=conn, redis=redis)
            if actor.role != "student" or actor.student_id is None:
                raise AppException(ErrorCode.FORBIDDEN)
            async with _transaction(conn):
                year = await _active_year(conn, expected_year["year_id"])
                await _eligible_student(conn, actor.student_id, year["year_id"])
                async with conn.cursor(cursor=DictCursor) as cur:
                    await cur.execute(
                        """INSERT INTO volunteer_plans
                           (student_id, year_id, title, location_type, category, organization,
                            start_date, end_date, estimated_hours, is_holiday, has_no_classes,
                            special_reason, plan_content, file_path, original_filename)
                           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                        (
                            actor.student_id,
                            year["year_id"],
                            payload.title,
                            payload.location_type,
                            payload.category,
                            payload.organization,
                            payload.start_date,
                            payload.end_date,
                            payload.estimated_hours,
                            payload.is_holiday,
                            payload.has_no_classes,
                            payload.special_reason,
                            payload.plan_content,
                            saved["file_path"] if saved else None,
                            saved["original_filename"] if saved else None,
                        ),
                    )
                    plan_id = int(cur.lastrowid)
                await _audit(conn, actor, "VOLUNTEER_PLAN_CREATE", plan_id)
                result = _view(await _fetch(conn, plan_id))
        return result
    except BaseException:
        # DB 세션/락을 먼저 반환하고 파일 삭제와 단회 쿼터 환급을 수행합니다.
        if saved is not None:
            await discard_plan_attachment(saved, actor, redis)
        raise


async def get_plan(conn: Any, actor: Actor, plan_id: int) -> PlanView:
    await authorize_plan(conn, actor, plan_id)
    async with _transaction(conn):
        row = await authorize_plan(conn, actor, plan_id)
        await _audit(conn, actor, "VOLUNTEER_PLAN_READ", plan_id)
        return _view(row)


async def list_plans(
    conn: Any,
    actor: Actor,
    pagination: PaginationParams,
    *,
    student_id: int | None,
    status: str | None,
    year: int | None,
) -> PlanList:
    if actor.role not in {"student", "teacher", "admin"}:
        raise AppException(ErrorCode.FORBIDDEN)
    if student_id is not None:
        await authorize_student_access(actor, student_id, conn, year=year)
    if actor.role == "student":
        if actor.student_id is None:
            raise AppException(ErrorCode.FORBIDDEN)
        student_id = actor.student_id
    teacher_id = None
    if actor.role == "teacher":
        await resolve_teacher_scope(actor, conn)
        if actor.teachers_id is None:
            raise AppException(ErrorCode.FORBIDDEN_CLASS_ACCESS)
        teacher_id = actor.teachers_id
    params = (student_id, student_id, status, status, year, year, teacher_id, teacher_id)
    async with _transaction(conn):
        async with conn.cursor(cursor=DictCursor) as cur:
            await cur.execute(
                """SELECT COUNT(*) AS total FROM volunteer_plans vp
                   JOIN academic_years ay ON ay.year_id = vp.year_id
                   WHERE vp.is_deleted = FALSE
                   AND (%s IS NULL OR vp.student_id = %s) AND (%s IS NULL OR vp.status = %s)
                   AND (%s IS NULL OR ay.year = %s)
                   AND (%s IS NULL OR EXISTS (
                     SELECT 1 FROM student_academic_records sar
                     JOIN teacher_yearly_assignments tya
                       ON tya.year_id = sar.year_id AND tya.grade = sar.grade AND tya.`class` = sar.`class`
                     WHERE sar.student_id = vp.student_id AND sar.year_id = vp.year_id
                     AND tya.teacher_id = %s AND tya.is_active = TRUE
                     AND tya.position IN ('정담임', '부담임')))""",
                params,
            )
            total = int((await cur.fetchone())["total"])
            await cur.execute(
                """SELECT vp.plan_id, vp.student_id, vp.year_id, vp.title, vp.location_type,
                   vp.category, vp.organization, vp.start_date, vp.end_date, vp.estimated_hours,
                   vp.is_holiday, vp.has_no_classes, vp.special_reason, vp.plan_content,
                   vp.file_path, vp.status, vp.review_comment, vp.reviewed_at, vp.version,
                   vp.created_at, vp.updated_at
                   FROM volunteer_plans vp JOIN academic_years ay ON ay.year_id = vp.year_id
                   WHERE vp.is_deleted = FALSE
                   AND (%s IS NULL OR vp.student_id = %s) AND (%s IS NULL OR vp.status = %s)
                   AND (%s IS NULL OR ay.year = %s)
                   AND (%s IS NULL OR EXISTS (
                     SELECT 1 FROM student_academic_records sar
                     JOIN teacher_yearly_assignments tya
                       ON tya.year_id = sar.year_id AND tya.grade = sar.grade AND tya.`class` = sar.`class`
                     WHERE sar.student_id = vp.student_id AND sar.year_id = vp.year_id
                     AND tya.teacher_id = %s AND tya.is_active = TRUE
                     AND tya.position IN ('정담임', '부담임')))
                   ORDER BY vp.plan_id DESC LIMIT %s OFFSET %s""",
                (*params, pagination.size, pagination.offset),
            )
            rows = await cur.fetchall()
        for row in rows:
            await authorize_student_access(actor, row["student_id"], conn, year_id=row["year_id"])
        await _audit(conn, actor, "VOLUNTEER_PLAN_LIST")
        return PlanList(total=total, items=[_view(row) for row in rows])


async def mutate_plan(
    conn: Any,
    actor: Actor,
    plan_id: int,
    *,
    version: int,
    update: PlanUpdate | None = None,
    review: PlanReview | None = None,
    delete: bool = False,
) -> PlanView | PlanDeleted:
    if review is not None:
        if actor.role not in {"teacher", "admin"}:
            raise AppException(ErrorCode.FORBIDDEN)
    elif actor.role != "student" and not (delete and actor.role == "admin"):
        raise AppException(ErrorCode.FORBIDDEN)
    await authorize_plan(conn, actor, plan_id)
    async with _transaction(conn):
        row = await _fetch(conn, plan_id, lock=True)
        await _active_year(conn, row["year_id"])
        await _eligible_student(conn, row["student_id"], row["year_id"])
        await assert_optimistic_lock(
            conn, "volunteer_plans", "plan_id", plan_id, version, 1 if row["version"] == version else 0
        )
        if review is not None:
            if row["status"] != "SUBMITTED":
                raise AppException(ErrorCode.VALIDATION_ERROR, "대기 중인 계획서만 심사할 수 있습니다.")
            _validate(row)
        elif row["status"] not in {"SUBMITTED", "REJECTED"}:
            raise AppException(ErrorCode.CONFLICT if delete else ErrorCode.VALIDATION_ERROR)
        async with conn.cursor(cursor=DictCursor) as cur:
            if delete:
                await cur.execute(
                    "SELECT volunteer_id FROM volunteer_records WHERE plan_id = %s AND is_deleted = FALSE LIMIT 1",
                    (plan_id,),
                )
                if await cur.fetchone():
                    raise AppException(ErrorCode.CONFLICT)
                await cur.execute(
                    """UPDATE volunteer_plans SET status = 'CANCELLED', is_deleted = TRUE, version = version + 1
                       WHERE plan_id = %s AND version = %s AND is_deleted = FALSE""",
                    (plan_id, version),
                )
                action = "VOLUNTEER_PLAN_DELETE"
            elif review is not None:
                await cur.execute(
                    """UPDATE volunteer_plans SET status = %s, review_comment = %s, reviewer_id = %s,
                       reviewed_at = NOW(), version = version + 1
                       WHERE plan_id = %s AND version = %s AND is_deleted = FALSE""",
                    (review.status, review.review_comment, actor.teachers_id, plan_id, version),
                )
                action = "VOLUNTEER_PLAN_REVIEW"
            else:
                if update is None:
                    raise AppException(ErrorCode.VALIDATION_ERROR)
                row.update(update.model_dump(exclude_unset=True, exclude={"version"}))
                _validate(row)
                await cur.execute(
                    """UPDATE volunteer_plans SET title = %s, organization = %s, estimated_hours = %s,
                       plan_content = %s, status = 'SUBMITTED', reviewer_id = NULL, review_comment = NULL,
                       reviewed_at = NULL, version = version + 1
                       WHERE plan_id = %s AND version = %s AND is_deleted = FALSE""",
                    (row["title"], row["organization"], row["estimated_hours"], row["plan_content"], plan_id, version),
                )
                action = "VOLUNTEER_PLAN_UPDATE"
            await assert_optimistic_lock(conn, "volunteer_plans", "plan_id", plan_id, version, cur.rowcount)
        await _audit(conn, actor, action, plan_id)
        if delete:
            return PlanDeleted(plan_id=plan_id, version=version + 1)
        return _view(await _fetch(conn, plan_id))
