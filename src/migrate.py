import os
from src.database import get_pool

MIGRATIONS_DIR = os.path.join(os.path.dirname(__file__), "..", "migrations")

async def run_migrations():
    pool = get_pool()
    for filename in sorted(os.listdir(MIGRATIONS_DIR)):
        if not filename.endswith(".sql"):
            continue
        with open(os.path.join(MIGRATIONS_DIR, filename), 'r', encoding='utf-8-sig') as f:
            sql = f.read()
        async with pool.acquire() as conn:
            await conn.execute(sql)
        print(f"Migration applied: {filename}")