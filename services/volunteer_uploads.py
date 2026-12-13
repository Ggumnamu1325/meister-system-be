"""계획서 첨부도 공통 업로드와 같은 Redis 사용자별 예산을 소비합니다."""

from fastapi import UploadFile

from core.authorization import Actor
from core.circuit_breaker import StrictRedisWrapper
from core.exceptions import AppException, ErrorCode
from core.security import check_rate_limit
from core.storage import delete_upload_files_safely, save_upload_file

# 기존 /uploads와 동일한 키·한도. 동결 코어 및 타 파트 라우터는 변경하지 않습니다.
_DAILY_BYTES = 500 * 1024 * 1024
_CONSUME_BYTES = """
local cur = tonumber(redis.call('GET', KEYS[1]) or '0')
local inc = tonumber(ARGV[1])
local lim = tonumber(ARGV[2])
local ttl_sec = tonumber(ARGV[3])
if cur + inc > lim then return -1 end
local nxt = redis.call('INCRBY', KEYS[1], inc)
if redis.call('TTL', KEYS[1]) < 0 then redis.call('EXPIRE', KEYS[1], ttl_sec) end
return nxt
"""


async def save_plan_attachment(file: UploadFile, actor: Actor, redis: StrictRedisWrapper) -> dict:
    await check_rate_limit(redis, f"rl:upload:{actor.uuid}", limit=10, window_seconds=60)
    await check_rate_limit(redis, f"quota:upload:count:{actor.uuid}", limit=100, window_seconds=86400)
    key = f"quota:upload:bytes:{actor.uuid}"
    if int(await redis.get(key) or 0) >= _DAILY_BYTES:
        raise AppException(ErrorCode.RATE_LIMIT_EXCEEDED, "일일 파일 업로드 용량 한도를 초과했습니다.")
    saved = await save_upload_file(file, category="volunteer_plans")
    try:
        consumed = await redis.eval(_CONSUME_BYTES, 1, key, int(saved["file_size"]), _DAILY_BYTES, 86400)
        if int(consumed) < 0:
            raise AppException(ErrorCode.RATE_LIMIT_EXCEEDED, "일일 파일 업로드 용량 한도를 초과했습니다.")
    except BaseException:
        await delete_upload_files_safely([saved["file_path"]])
        raise
    return saved
