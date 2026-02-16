import json
import asyncpg
from src.config import settings

_pool: asyncpg.Pool | None = None


async def _init_connection(conn: asyncpg.Connection):
    await conn.set_type_codec(
        'jsonb',
        encoder=json.dumps,
        decoder=json.loads,
        schema='pg_catalog',
    )


async def create_pool():
    global _pool
    _pool = await asyncpg.create_pool(
        dsn=settings.bots_database_url,
        min_size=2,
        max_size=10,
        init=_init_connection,
    )


async def close_pool():
    global _pool
    if _pool:
        await _pool.close()


def get_pool() -> asyncpg.Pool:
    return _pool
