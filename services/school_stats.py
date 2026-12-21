import json
from collections import Counter
from time import monotonic

from core.exceptions import AppException, ErrorCode
from services.operations import operation, school_year
from services.student_annual_status import load_annual_status


async def cohort(conn, cur, year, grade=None, class_no=None, progress=None):
    await cur.execute(
        """SELECT s.student_id,s.name FROM students s
        JOIN student_academic_records r ON r.student_id=s.student_id
        WHERE r.year_id=%s AND (%s IS NULL OR r.grade=%s) AND (%s IS NULL OR r.class=%s)
        AND r.record_status NOT IN ('TRANSFERRED_OUT','DROPPED_OUT','LEAVE')
        AND COALESCE(s.is_deleted,0)=0 AND (s.retention_until IS NULL OR s.retention_until>=CURDATE())
        ORDER BY r.grade,r.class,r.number,s.student_id""",
        (year["year_id"], grade, grade, class_no, class_no),
    )
    students = await cur.fetchall()
    for index, student in enumerate(students):
        if progress and index % 10 == 0:
            await progress(index, len(students))
        student.update(await load_annual_status(conn, student["student_id"], year["year"]))
    return students


def overview(year, rows):
    statuses = Counter(r["cert_status"] for r in rows)
    counts = Counter()
    passed = Counter()
    for row in rows:
        for area in row["areas"]:
            counts[area["name"]] += 1
            passed[area["name"]] += area["status"] == "달성"
    return {
        "year": year,
        "total_students": len(rows),
        "certifiable_count": statuses["달성"],
        "reviewing_count": statuses["검토중"],
        "unmet_count": statuses["미달성"],
        "area_stats": [{"area_name": k, "pass_rate": round(100 * passed[k] / n, 2)} for k, n in counts.items()],
    }


async def correct_scores(cur, year_id, grade, actor):
    await cur.execute(
        """SELECT b.submission_id,b.status_code,b.granted_score,i.max_score,
        r.grade,b.activity_date,m.is_closed
        FROM submissions b JOIN evaluation_items i ON i.item_id=b.item_id
        JOIN certification_areas a ON a.area_id=i.area_id
        JOIN student_academic_records r ON r.student_id=b.student_id AND r.year_id=COALESCE(b.activity_year_id,a.year_id)
        JOIN students s ON s.student_id=b.student_id
        LEFT JOIN monthly_evaluation_closures m ON m.year_id=r.year_id AND m.grade=r.grade
           AND m.eval_month=MONTH(b.activity_date)
        WHERE r.year_id=%s AND (%s IS NULL OR r.grade=%s) AND COALESCE(b.is_deleted,0)=0
        AND COALESCE(s.is_deleted,0)=0 AND s.enrollment_status IN ('ENROLLED','RETAINED')
        AND r.record_status NOT IN ('TRANSFERRED_OUT','DROPPED_OUT','LEAVE')
        AND b.status_code IN (3,7,8) AND (b.granted_score>i.max_score OR b.granted_score<0)
        ORDER BY b.submission_id FOR UPDATE""",
        (year_id, grade, grade),
    )
    anomalies = await cur.fetchall()
    for row in anomalies:
        if row["status_code"] in (7, 8):
            raise AppException(ErrorCode.CONFLICT, "위원회 심의 또는 수여가 끝난 증빙의 배점을 변경할 수 없습니다.")
        if row["is_closed"] or (row["grade"] == 3 and not row["activity_date"]):
            raise AppException(ErrorCode.CONFLICT, "월별 마감 상태와 활동일을 확인하세요.")
        score = max(0, min(row["granted_score"], row["max_score"] or 0))
        await cur.execute(
            "UPDATE submissions SET granted_score=%s,version=version+1 WHERE submission_id=%s",
            (score, row["submission_id"]),
        )
        await cur.execute(
            """INSERT INTO submissions_logs(submission_id,modifier_uuid,action_type,
            old_status_code,new_status_code,old_score,new_score,comment)
            VALUES(%s,%s,'SCORE_MODIFY',%s,%s,%s,%s,'배점 범위 보정')""",
            (row["submission_id"], actor.uuid, row["status_code"], row["status_code"], row["granted_score"], score),
        )
    return len(anomalies)


async def recalculate(actor, ip, body, progress=None):
    start = monotonic()
    details = body.model_dump()
    async with operation(actor, ip, "SCORE_RECALCULATE", "ACADEMIC_YEAR", body.year, details) as (conn, cur):
        year = await school_year(cur, body.year, write=True)
        year_id = year["year_id"]
        fixed = await correct_scores(cur, year_id, body.grade, actor) if body.fix_anomalies else 0
        rows = await cohort(conn, cur, year, body.grade, progress=progress)
        for row in rows:
            kind = f"GRADE_{row['grade']}"
            await cur.execute(
                """SELECT snapshot_id,finalized_at,policy_year_id FROM student_certification_snapshots
                WHERE student_id=%s AND snapshot_type=%s FOR UPDATE""",
                (row["student_id"], kind),
            )
            old = await cur.fetchone()
            if old and (old["finalized_at"] or old["policy_year_id"] != year_id):
                raise AppException(ErrorCode.CONFLICT, "확정된 학년 또는 다른 학년도의 기록입니다.")
            values = (
                row["total_score"],
                row["cert_status"] == "달성",
                json.dumps(row["areas"], ensure_ascii=False, default=str),
            )
            if old:
                await cur.execute(
                    """UPDATE student_certification_snapshots SET total_score=%s,is_certified=%s,
                    area_scores_json=%s,calculated_at=NOW() WHERE snapshot_id=%s""",
                    (*values, old["snapshot_id"]),
                )
            else:
                await cur.execute(
                    """INSERT INTO student_certification_snapshots
                    (total_score,is_certified,area_scores_json,student_id,policy_year_id,snapshot_type)
                    VALUES(%s,%s,%s,%s,%s,%s)""",
                    (*values, row["student_id"], year_id, kind),
                )
        details.update(fixed=fixed, count=len(rows))
    return {
        "recalculated_count": len(rows),
        "fixed_anomalies_count": fixed,
        "elapsed_time_ms": int((monotonic() - start) * 1000),
    }
