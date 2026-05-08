import json
import uuid
import asyncpg


class BotRepository:

    def __init__(self, conn: asyncpg.Connection):
        self.conn = conn

    async def get_bot(self, bot_id: uuid.UUID) -> asyncpg.Record | None:
        return await self.conn.fetchrow(
            """
            SELECT id, owner_id, name, model_type, api_key_hash, api_key_hint,
                   created_at, updated_at
            FROM bots.bots
            WHERE id = $1
            """,
            bot_id,
        )

    async def get_bots_by_user(self, user_id: uuid.UUID) -> list[asyncpg.Record]:
        return await self.conn.fetch(
            """
            SELECT id, owner_id, name, model_type, api_key_hash, api_key_hint,
                   created_at, updated_at
            FROM bots.bots
            WHERE owner_id = $1
            ORDER BY created_at DESC
            """,
            user_id,
        )

    async def update_bot(
        self,
        bot_id: uuid.UUID,
        name: str,
    ) -> asyncpg.Record | None:
        return await self.conn.fetchrow(
            """
            UPDATE bots.bots
            SET name = $2, updated_at = now()
            WHERE id = $1
            RETURNING id, owner_id, name, model_type, api_key_hash, api_key_hint,
                      created_at, updated_at
            """,
            bot_id,
            name,
        )

    async def update_api_key(
        self,
        bot_id: uuid.UUID,
        key_hash: str,
        key_hint: str,
    ) -> None:
        await self.conn.execute(
            """
            UPDATE bots.bots
            SET api_key_hash = $2, api_key_hint = $3, updated_at = now()
            WHERE id = $1
            """,
            bot_id,
            key_hash,
            key_hint,
        )

    async def get_bot_by_key_hash(self, key_hash: str) -> asyncpg.Record | None:
        return await self.conn.fetchrow(
            """
            SELECT id, owner_id, name, model_type, api_key_hash, api_key_hint,
                   created_at, updated_at
            FROM bots.bots
            WHERE api_key_hash = $1
            """,
            key_hash,
        )

    async def get_bot_api_key_hash(self, bot_id: uuid.UUID) -> str | None:
        row = await self.conn.fetchrow(
            "SELECT api_key_hash FROM bots.bots WHERE id = $1",
            bot_id,
        )
        return row["api_key_hash"] if row else None

    async def delete_bot(self, bot_id: uuid.UUID):
        await self.conn.execute(
            "DELETE FROM bots.bots WHERE id = $1",
            bot_id,
        )

    # ── BotBuilds ─────────────────────────────────────────────────

    async def get_build(
        self, bot_id: uuid.UUID, target: str
    ) -> asyncpg.Record | None:
        return await self.conn.fetchrow(
            """
            SELECT id, bot_id, target, dataset_path, version_id, settings, updated_at
            FROM bots.bot_builds
            WHERE bot_id = $1 AND target = $2
            """,
            bot_id,
            target,
        )

    async def get_builds(self, bot_id: uuid.UUID) -> list[asyncpg.Record]:
        return await self.conn.fetch(
            """
            SELECT id, bot_id, target, dataset_path, version_id, settings, updated_at
            FROM bots.bot_builds
            WHERE bot_id = $1
            ORDER BY target
            """,
            bot_id,
        )

    async def next_version(self, bot_id: uuid.UUID) -> int:
        row = await self.conn.fetchrow(
            "UPDATE bots.bots SET version_counter = version_counter + 1 "
            "WHERE id = $1 RETURNING version_counter",
            bot_id,
        )
        return row["version_counter"]

    async def insert_bot_with_builds(
        self,
        bot_id: uuid.UUID,
        owner_id: uuid.UUID,
        name: str,
        model_type: str,
        test_dataset_path: str,
        test_settings: dict,
        test_version_id: int,
    ) -> None:
        async with self.conn.transaction():
            await self.conn.execute(
                """
                INSERT INTO bots.bots (id, owner_id, name, model_type, version_counter)
                VALUES ($1, $2, $3, $4, 1)
                """,
                bot_id,
                owner_id,
                name,
                model_type,
            )
            await self.conn.execute(
                """
                INSERT INTO bots.bot_builds (bot_id, target)
                VALUES ($1, 'production')
                """,
                bot_id,
            )
            await self.conn.execute(
                """
                INSERT INTO bots.bot_builds (bot_id, target, dataset_path, version_id, settings)
                VALUES ($1, 'test', $2, $3, $4)
                """,
                bot_id,
                test_dataset_path,
                test_version_id,
                json.dumps(test_settings),
            )

    async def get_all_production_builds(self) -> list[asyncpg.Record]:
        return await self.conn.fetch(
            """
            SELECT b.id AS bot_id, b.model_type,
                   bb.version_id, bb.settings, bb.dataset_path
            FROM bots.bots b
            JOIN bots.bot_builds bb ON bb.bot_id = b.id
            WHERE bb.target = 'production'
              AND bb.version_id IS NOT NULL
            """
        )

    async def update_build_on_success(
        self,
        bot_id: uuid.UUID,
        target: str,
        dataset_path: str,
        settings: dict,
        version_id: int,
    ) -> None:
        await self.conn.execute(
            """
            UPDATE bots.bot_builds
            SET dataset_path = $3, version_id = $4, settings = $5, updated_at = now()
            WHERE bot_id = $1 AND target = $2
            """,
            bot_id,
            target,
            dataset_path,
            version_id,
            json.dumps(settings),
        )

    # ── Outbox ────────────────────────────────────────────────────

    async def insert_outbox(self, queue: str, payload: dict):
        await self.conn.execute(
            "INSERT INTO bots.outbox (queue, payload) VALUES ($1, $2::jsonb)",
            queue,
            json.dumps(payload),
        )

    async def get_pending_outbox(self):
        return await self.conn.fetch(
            "SELECT id, queue, payload FROM bots.outbox ORDER BY created_at"
        )

    async def delete_outbox(self, outbox_id: uuid.UUID):
        await self.conn.execute("DELETE FROM bots.outbox WHERE id = $1", outbox_id)
