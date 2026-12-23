"""Public school data and private, school-provisioned roster imports."""

import asyncio
import base64
import binascii
import re
from datetime import datetime
from pathlib import Path

import httpx

from core.config import get_settings
from core.exceptions import AppException, ErrorCode
from core.security_utils import safe_http_request
from services.account_imports import MAX_BYTES, import_accounts

SCHOOL = "부산소프트웨어마이스터고등학교"
OFFICE = "C10"
INBOX = Path("/run/meister/neis")


async def fetch(resource, **params):
    key = get_settings().NEIS_API_KEY
    if not key or resource not in {"schoolInfo", "classInfo"}:
        raise AppException(ErrorCode.SERVICE_UNAVAILABLE, "나이스 조회 설정을 확인하세요.")
    try:
        async with asyncio.timeout(10):
            response = await safe_http_request(
                "GET",
                f"https://open.neis.go.kr/hub/{resource}",
                allowed_hosts=["open.neis.go.kr"],
                timeout=8,
                params={"KEY": key, "Type": "json", "pIndex": 1, "pSize": 1000, "ATPT_OFCDC_SC_CODE": OFFICE, **params},
            )
        response.raise_for_status()
        payload = response.json()
        if payload.get("RESULT", {}).get("CODE") == "INFO-200":
            return []
        rows = payload[resource][1]["row"]
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            raise ValueError
        return rows
    except (TimeoutError, httpx.HTTPError, ValueError, KeyError, TypeError, IndexError, AttributeError, AppException):
        raise AppException(ErrorCode.SERVICE_UNAVAILABLE, "나이스 응답을 확인할 수 없습니다.") from None


async def school_info():
    rows = await fetch("schoolInfo", SCHUL_NM=SCHOOL)
    try:
        (school,) = [r for r in rows if r["SCHUL_NM"] == SCHOOL and r["ATPT_OFCDC_SC_CODE"] == OFFICE]
        if not all(isinstance(school[k], str) and school[k].strip() for k in ("SD_SCHUL_CODE", "ATPT_OFCDC_SC_NM")):
            raise ValueError
        return {
            "school_code": school["SD_SCHUL_CODE"],
            "school_name": SCHOOL,
            "office_code": OFFICE,
            "office_name": school["ATPT_OFCDC_SC_NM"],
            "established_date": datetime.strptime(school["FOND_YMD"], "%Y%m%d").date().isoformat(),
            "api_status": "ONLINE",
        }
    except (KeyError, ValueError, TypeError):
        raise AppException(ErrorCode.SERVICE_UNAVAILABLE) from None


async def classes(year, grade):
    school = await school_info()
    rows = await fetch("classInfo", SD_SCHUL_CODE=school["school_code"], AY=year)
    result = {}
    for row in rows:
        try:
            if row["SD_SCHUL_CODE"] != school["school_code"] or int(row["AY"]) != year:
                continue
            g = int(row["GRADE"])
            if grade and g != grade:
                continue
            label = str(row["CLASS_NM"])
            number = int(re.search(r"(\d+)\s*반?$", label)[1])
            if g not in (1, 2, 3) or not 1 <= number <= 127:
                raise ValueError
            dept = row.get("DDDEP_NM") or ""
            name = label if label.endswith("반") else f"{label}반"
            if (g, number) in result and result[g, number]["class_name"] != f"{dept} {name}".strip():
                raise ValueError
            result[g, number] = {"year": year, "grade": g, "class_no": number, "class_name": f"{dept} {name}".strip()}
        except (KeyError, TypeError, ValueError):
            raise AppException(ErrorCode.SERVICE_UNAVAILABLE, "나이스 학급 정보를 확인하세요.") from None
    return [result[key] for key in sorted(result)]


async def enrich(cur, year_id, rows):
    await cur.execute(
        """SELECT r.grade,r.class,COUNT(*) n FROM student_academic_records r
        JOIN students s ON s.student_id=r.student_id WHERE r.year_id=%s AND COALESCE(s.is_deleted,0)=0
        AND r.record_status NOT IN ('TRANSFERRED_OUT','DROPPED_OUT','LEAVE')
        GROUP BY r.grade,r.class""",
        (year_id,),
    )
    counts = {(r["grade"], r["class"]): r["n"] for r in await cur.fetchall()}
    await cur.execute(
        """SELECT a.grade,a.class,t.name FROM teacher_yearly_assignments a
        JOIN teachers t ON t.teachers_id=a.teacher_id LEFT JOIN users u ON t.uuid=u.uuid
        WHERE COALESCE(u.is_deleted,0)=0 AND a.year_id=%s AND a.position='정담임'
        AND a.is_active=TRUE AND COALESCE(t.is_deleted,0)=0""",
        (year_id,),
    )
    teachers = {(r["grade"], r["class"]): r["name"] for r in await cur.fetchall()}
    for row in rows:
        key = (row["grade"], row["class_no"])
        row.update(homeroom_teacher=teachers.get(key), student_count=counts.get(key, 0))


def decode_xlsx(encoded):
    try:
        return base64.b64decode(encoded, validate=True)
    except (ValueError, binascii.Error):
        raise AppException(ErrorCode.INVALID_FILE_TYPE) from None


def roster(year):
    path = INBOX / f"{year}.xlsx"
    try:
        if not path.is_file() or path.is_symlink():
            raise AppException(ErrorCode.SERVICE_UNAVAILABLE, "해당 학년도의 나이스 명렬을 준비하세요.")
        with path.open("rb") as stream:
            return stream.read(MAX_BYTES + 1)
    except OSError:
        raise AppException(ErrorCode.SERVICE_UNAVAILABLE) from None


async def sync_students(actor, ip, body, progress=None, *, redis, request):
    data = decode_xlsx(body.roster_base64) if body.roster_base64 else await asyncio.to_thread(roster, body.year)
    return await import_accounts(actor, ip, data, body.year, body, progress, redis=redis, request=request)
