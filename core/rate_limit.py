import time
import uuid

from redis.asyncio import Redis

# Atomic sliding-window rate limiter in Lua.
# KEYS[1] = sorted set key
# ARGV[1] = now_ms
# ARGV[2] = window_ms
# ARGV[3] = limit
# ARGV[4] = unique member id
_SLIDING_WINDOW_LUA = """
local key = KEYS[1]
local now = tonumber(ARGV[1])
local window = tonumber(ARGV[2])
local limit = tonumber(ARGV[3])
local member = ARGV[4]

redis.call('ZREMRANGEBYSCORE', key, 0, now - window)
local count = redis.call('ZCARD', key)
if count >= limit then
    local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
    local retry_ms = window
    if #oldest >= 2 then
        retry_ms = math.max(1000, (tonumber(oldest[2]) + window) - now)
    end
    return {0, math.ceil(retry_ms / 1000)}
end

redis.call('ZADD', key, now, member)
redis.call('PEXPIRE', key, window)
return {1, 0}
"""


async def check_rate_limit(
    redis: Redis,
    scope: str,
    user_id: str,
    limit: int,
    window_seconds: int = 60,
) -> tuple[bool, int]:
    now_ms = int(time.time() * 1000)
    window_ms = window_seconds * 1000
    key = f"rl:{scope}:{user_id}"
    member = f"{now_ms}:{uuid.uuid4().hex}"
    result = await redis.eval(  # type: ignore[misc]
        _SLIDING_WINDOW_LUA,
        1,
        key,
        str(now_ms),
        str(window_ms),
        str(limit),
        member,
    )
    allowed = int(result[0]) == 1
    retry_after = int(result[1])
    return allowed, max(1, retry_after) if not allowed else 0
