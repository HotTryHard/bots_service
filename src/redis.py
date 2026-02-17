import redis.asyncio as aio_redis
from src.config import settings

_redis = None


async def init_redis():
    global _redis
    _redis = aio_redis.from_url(settings.redis_url, decode_responses=True)


async def close_redis():
    global _redis
    if _redis:
        await _redis.aclose()


def get_redis():
    return _redis
