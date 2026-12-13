"""학년도 운영, 공식 배점 초기화 및 동적 급간."""

from contextlib import asynccontextmanager
from datetime import UTC

from asyncmy.cursors import DictCursor
from asyncmy.errors import IntegrityError

from core.audit import write_audit_log
from core.exceptions import AppException, ErrorCode
from schemas.common import KST, now_kst_iso
from schemas.criteria import Threshold, YearView
from services.calculator import calculate_student_certification

OFFICIAL = (
    ("직업기초능력", 10, 90),
    ("전문기술역량", 30, 270),
    ("인성/직업의식", 20, 180),
    ("인문학적 소양", 20, 180),
    ("외국어 능력", 20, 180),
)


@asynccontextmanager
async def transaction(conn, actor, action, year):
    await conn.autocommit(False)
    try:
        async with conn.cursor(cursor=DictCursor) as cur:
            yield cur
        await write_audit_log(
            conn,
            actor_uuid=actor.uuid if actor else None,
            actor_role=actor.role if actor else "system",
            action_type=action,
            target_type="academic_years",
            target_id=year,
            raise_on_error=True,
        )
        await conn.commit()
    except IntegrityError as exc:
        await conn.rollback()
        if exc.args[0] == 1062:
            raise AppException(ErrorCode.CONFLICT, "학년도 또는 활성 연도가 중복됩니다.") from exc
        raise
    except BaseException:
        await conn.rollback()
        raise
    finally:
        await conn.autocommit(True)


async def years(conn):
    async with conn.cursor(cursor=DictCursor) as cur:
        await cur.execute("SELECT year,status,is_activated,created_at FROM academic_years ORDER BY year DESC")
        rows = await cur.fetchall()
        return [
            YearView(
                year=r["year"],
                status=r["status"],
                is_activated=bool(r["is_activated"]),
                created_at=r["created_at"].replace(tzinfo=UTC).astimezone(KST) if r["created_at"] else None,
            )
            for r in rows
        ]


async def lock_year(cur, year):
    await cur.execute("SELECT year_id,status FROM academic_years WHERE year=%s FOR UPDATE", (year,))
    row = await cur.fetchone()
    if not row:
        raise AppException(ErrorCode.NOT_FOUND)
    if row["status"] == "CLOSED":
        raise AppException(ErrorCode.INACTIVE_YEAR)
    return row["year_id"]


async def create_year(conn, actor, body):
    async with transaction(conn, actor, "CREATE_YEAR", body.year) as cur:
        await cur.execute(
            """INSERT INTO academic_years(year,status,is_activated,archived_at)
            VALUES (%s,%s,%s,IF(%s='CLOSED',UTC_TIMESTAMP(),NULL))""",
            (body.year, body.status, body.status == "ACTIVE", body.status),
        )
        if body.year == 2026:
            await seed(cur, cur.lastrowid)
    return body


async def change_year(conn, actor, year, body):
    active = body.status == "ACTIVE"
    async with transaction(conn, actor, "CHANGE_YEAR", year) as cur:
        year_id = await lock_year(cur, year)
        await cur.execute(
            """UPDATE academic_years SET status=%s,is_activated=%s,
            archived_at=IF(%s='CLOSED',UTC_TIMESTAMP(),NULL) WHERE year_id=%s""",
            (body.status, active, body.status, year_id),
        )
    return {"year": year, "status": body.status, "is_activated": active, "updated_at": now_kst_iso()}


async def seed(cur, year_id):
    await cur.execute("SELECT area_id FROM certification_areas WHERE year_id=%s LIMIT 1", (year_id,))
    if await cur.fetchone():
        raise AppException(ErrorCode.CONFLICT)
    await cur.execute(
        """INSERT INTO certification_policies(year_id, required_min_area_grade, pass_grades_json)
        VALUES (%s,'B',JSON_ARRAY('S','A','B'))""",
        (year_id,),
    )
    for order, (name, ratio, score) in enumerate(OFFICIAL, 1):
        await cur.execute(
            """INSERT INTO certification_areas(year_id,name,ratio_pct,max_score,display_order)
            VALUES (%s,%s,%s,%s,%s)""",
            (year_id, name, ratio, score, order),
        )
        area_id = cur.lastrowid
        await cur.executemany(
            "INSERT INTO area_grade_thresholds(year_id,area_id,grade) VALUES (%s,%s,%s)",
            [(year_id, area_id, g) for g in range(4)],
        )
    await cur.execute(
        """SELECT name,ratio_pct,max_score FROM certification_areas
        WHERE year_id=%s ORDER BY display_order""",
        (year_id,),
    )
    rows = await cur.fetchall()
    if (
        tuple((r["name"], r["ratio_pct"], r["max_score"]) for r in rows) != OFFICIAL
        or sum(r["ratio_pct"] for r in rows) != 100
        or sum(r["max_score"] for r in rows) != 900
    ):
        raise AppException(ErrorCode.VALIDATION_ERROR, "공식 5영역 배점 오류")


async def load_thresholds(conn, year, grade):
    async with conn.cursor(cursor=DictCursor) as cur:
        await cur.execute(
            """SELECT a.area_id,a.name AS area_name,t.grade,t.s_threshold_pct,t.a_threshold_pct,
            t.b_threshold_pct,t.s_min_score,t.a_min_score,t.b_min_score
            FROM academic_years y JOIN certification_areas a ON a.year_id=y.year_id
            JOIN area_grade_thresholds t ON t.year_id=y.year_id AND t.area_id=a.area_id
            WHERE ((%s IS NULL AND y.status='ACTIVE') OR y.year=%s)
            AND ((%s IS NULL AND t.grade BETWEEN 1 AND 3) OR t.grade=%s)
            ORDER BY t.grade,a.display_order,a.area_id""",
            (year, year, grade, grade),
        )
        return await cur.fetchall()


async def threshold_views(conn, year, grade):
    return [Threshold(**{k: r[k] for k in Threshold.model_fields}) for r in await load_thresholds(conn, year, grade)]


async def evaluate_grade(conn, year, grade, areas, submissions, merits, **kwargs):
    rules = {r["area_id"]: r for r in await load_thresholds(conn, year, grade)}
    if not areas or any(a["area_id"] not in rules for a in areas):
        raise AppException(ErrorCode.CONFLICT, "학년별 급간 설정이 누락되었습니다.")
    return calculate_student_certification(
        areas, submissions, merits, student_grade=grade, thresholds_by_area=rules, **kwargs
    )


async def save_thresholds(conn, actor, body):
    grouped = body.grouped()
    async with transaction(conn, actor, "SET_THRESHOLDS", body.year) as cur:
        year_id = await lock_year(cur, body.year)
        await cur.execute("SELECT area_id,grade FROM certification_areas WHERE year_id=%s FOR UPDATE", (year_id,))
        areas = {r["area_id"]: r["grade"] for r in await cur.fetchall()}
        for (area, grade), levels in grouped.items():
            if areas.get(area) not in (0, grade):
                raise AppException(ErrorCode.VALIDATION_ERROR, "해당 연도·학년의 영역이 아닙니다.")
            cuts = (levels["S"], levels["A"], levels["B"])
            await cur.execute(
                """INSERT INTO area_grade_thresholds
                (year_id,grade,area_id,s_threshold_pct,a_threshold_pct,b_threshold_pct)
                VALUES (%s,%s,%s,%s,%s,%s) ON DUPLICATE KEY UPDATE
                s_threshold_pct=%s,a_threshold_pct=%s,b_threshold_pct=%s""",
                (year_id, grade, area, *cuts, *cuts),
            )
    grades = {g for _, g in grouped}
    return {
        "year": body.year,
        "grade": next(iter(grades)) if len(grades) == 1 else None,
        "saved_count": len(body.thresholds),
        "updated_at": now_kst_iso(),
    }


async def remove_threshold(conn, actor, year, grade, area_id):
    async with transaction(conn, actor, "DELETE_THRESHOLD", year) as cur:
        year_id = await lock_year(cur, year)
        await cur.execute(
            "DELETE FROM area_grade_thresholds WHERE year_id=%s AND grade=%s AND area_id=%s", (year_id, grade, area_id)
        )
        if not cur.rowcount:
            raise AppException(ErrorCode.NOT_FOUND)
    return {"year": year, "grade": grade, "area_id": area_id}
