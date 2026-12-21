import asyncio
import json
import time

from asyncmy.cursors import DictCursor
from asyncmy.errors import MySQLError

from core.exceptions import AppException, ErrorCode
from services.accounts import as_kst
from services.tasks import status
from services.volunteer_db import plan_database


def event(name, payload, id_=None):
    prefix = f"id: {id_}\n" if id_ is not None else ""
    return f"{prefix}event: {name}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


async def alive(actor, redis):
    if time.time() >= (actor.exp or actor.iat + 3600):
        return False
    blocked, revoked = await redis.mget(f"blacklist:{actor.jti}", f"user_token_revoked_at:{actor.uuid}")
    return not blocked and (not revoked or float(revoked) < actor.iat)


async def progress_events(request, actor, redis, row):
    while not await request.is_disconnected() and await alive(actor, redis):
        task_id = row["task_id"]
        yield event(
            "progress",
            {
                "task_id": task_id,
                "progress": row["progress_pct"],
                "processed": row["processed_items"],
                "total": row["total_items"],
            },
        )
        if row["status"] in ("COMPLETED", "FAILED"):
            yield event("complete", {"task_id": task_id, "status": row["status"], "error_count": row["error_count"]})
            return
        await asyncio.sleep(2)
        row = await status(actor, redis, task_id)


async def notifications(actor, after):
    try:
        async with plan_database() as conn, conn.cursor(cursor=DictCursor) as cur:
            await cur.execute(
                """SELECT n.notification_id id,n.category type,n.title,n.message,n.created_at,
                m.threshold_points AS alert_points,n.target_id
                FROM notifications n LEFT JOIN merit_alert_thresholds m ON n.category='DEMERIT_ALERT'
                AND n.target_type='MERIT_THRESHOLD' AND n.target_id REGEXP '^[0-9]+:[0-9]+:[0-9]+$'
                AND CAST(SUBSTRING_INDEX(n.target_id,':',-1) AS UNSIGNED)=m.threshold_id
                WHERE n.recipient_uuid=%s AND n.notification_id>%s AND (%s IS NOT NULL OR n.is_read=FALSE)
                ORDER BY n.notification_id LIMIT 100""",
                (actor.uuid, after or 0, after),
            )
            rows = await cur.fetchall()
    except MySQLError as exc:
        raise AppException(ErrorCode.SERVICE_UNAVAILABLE) from exc
    return rows


async def notification_events(request, actor, redis, after, rows):
    while not await request.is_disconnected() and await alive(actor, redis):
        if not rows:
            yield ": heartbeat\n\n"
        for row in rows:
            after = row["id"]
            row["created_at"] = as_kst(row["created_at"])
            level = row.pop("alert_points")
            target = row.pop("target_id")
            alert = row["type"] == "DEMERIT_ALERT"
            if alert and level is not None:
                row.update(type="DEMERIT_THRESHOLD", level=float(level), student_id=int(target.split(":")[0]))
            yield event("demerit_alert" if alert else "notification", row, after)
        await asyncio.sleep(3)
        rows = await notifications(actor, after)
