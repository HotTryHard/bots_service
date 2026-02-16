import uuid
import json
import asyncpg


class BotRepository:

    def __init__(self, conn: asyncpg.Connection):
        self.conn = conn

    # ── Bots ──────────────────────────────────────────────────────

    async def insert_bot(
        self,
        owner_id: uuid.UUID,
        name: str,
        model_type: str,
    ) -> asyncpg.Record:
        return await self.conn.fetchrow(
            """
            INSERT INTO bots.bots (owner_id, name, model_type)
            VALUES ($1, $2, $3)
            RETURNING id, owner_id, name, model_type, api_key, created_at, updated_at
            """,
            owner_id,
            name,
            model_type,
        )

    async def get_bot(self, bot_id: uuid.UUID) -> asyncpg.Record | None:
        return await self.conn.fetchrow(
            """
            SELECT id, owner_id, name, model_type, api_key, created_at, updated_at
            FROM bots.bots
            WHERE id = $1
            """,
            bot_id,
        )

    async def get_bot_by_api_key(self, api_key: uuid.UUID) -> asyncpg.Record | None:
        return await self.conn.fetchrow(
            """
            SELECT id, owner_id, name, model_type, api_key, created_at, updated_at
            FROM bots.bots
            WHERE api_key = $1
            """,
            api_key,
        )

    async def get_bots_by_user(self, user_id: uuid.UUID) -> list[asyncpg.Record]:
        return await self.conn.fetch(
            """
            SELECT id, owner_id, name, model_type, api_key, created_at, updated_at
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
        model_type: str,
    ) -> asyncpg.Record | None:
        return await self.conn.fetchrow(
            """
            UPDATE bots.bots
            SET name = $2, model_type = $3, updated_at = now()
            WHERE id = $1
            RETURNING id, owner_id, name, model_type, api_key, created_at, updated_at
            """,
            bot_id,
            name,
            model_type,
        )

    async def delete_bot(self, bot_id: uuid.UUID):
        await self.conn.execute(
            "DELETE FROM bots.bots WHERE id = $1",
            bot_id,
        )

    # ── BotBuilds ─────────────────────────────────────────────────

    async def insert_build(
        self, bot_id: uuid.UUID, target: str
    ) -> asyncpg.Record:
        return await self.conn.fetchrow(
            """
            INSERT INTO bots.bot_builds (bot_id, target)
            VALUES ($1, $2)
            RETURNING id, bot_id, target, dataset_path, version_id, settings, status, updated_at
            """,
            bot_id,
            target,
        )

    async def get_build(
        self, bot_id: uuid.UUID, target: str
    ) -> asyncpg.Record | None:
        return await self.conn.fetchrow(
            """
            SELECT id, bot_id, target, dataset_path, version_id, settings, status, updated_at
            FROM bots.bot_builds
            WHERE bot_id = $1 AND target = $2
            """,
            bot_id,
            target,
        )

    async def get_builds(self, bot_id: uuid.UUID) -> list[asyncpg.Record]:
        return await self.conn.fetch(
            """
            SELECT id, bot_id, target, dataset_path, version_id, settings, status, updated_at
            FROM bots.bot_builds
            WHERE bot_id = $1
            ORDER BY target
            """,
            bot_id,
        )

    async def get_build_by_version_id(self, version_id: uuid.UUID) -> asyncpg.Record | None:
        return await self.conn.fetchrow(
            """
            SELECT bb.id, bb.bot_id, bb.target, bb.dataset_path, bb.version_id,
                   bb.settings, bb.status, bb.updated_at,
                   b.model_type
            FROM bots.bot_builds bb
            JOIN bots.bots b ON b.id = bb.bot_id
            WHERE bb.version_id = $1
            """,
            version_id,
        )

    async def update_build_dataset(
        self, bot_id: uuid.UUID, target: str, dataset_path: str
    ):
        await self.conn.execute(
            """
            UPDATE bots.bot_builds
            SET dataset_path = $3, updated_at = now()
            WHERE bot_id = $1 AND target = $2
            """,
            bot_id,
            target,
            dataset_path,
        )

    async def update_build_settings(
        self, bot_id: uuid.UUID, target: str, settings: dict
    ):
        await self.conn.execute(
            """
            UPDATE bots.bot_builds
            SET settings = $3, updated_at = now()
            WHERE bot_id = $1 AND target = $2
            """,
            bot_id,
            target,
            json.dumps(settings),
        )

    async def update_build_training(
        self, bot_id: uuid.UUID, target: str, version_id: uuid.UUID
    ):
        await self.conn.execute(
            """
            UPDATE bots.bot_builds
            SET version_id = $3, status = 'training', updated_at = now()
            WHERE bot_id = $1 AND target = $2
            """,
            bot_id,
            target,
            version_id,
        )

    async def update_build_status(
        self, bot_id: uuid.UUID, target: str, status: str
    ):
        await self.conn.execute(
            """
            UPDATE bots.bot_builds
            SET status = $3, updated_at = now()
            WHERE bot_id = $1 AND target = $2
            """,
            bot_id,
            target,
            status,
        )
