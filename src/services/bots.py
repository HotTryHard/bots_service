import uuid
import json
from decimal import Decimal
import asyncpg
from src.repositories.bots import BotRepository
from src import storage, job_client

TRAIN_COST = Decimal("10.0")


class BotService:

    def __init__(self, conn: asyncpg.Connection):
        self.conn = conn
        self.repo = BotRepository(conn)

    # ── CRUD ботов ────────────────────────────────────────────────

    async def create_bot(
        self,
        owner_id: uuid.UUID,
        name: str,
        model_type: str,
        test_dataset: bytes,
    ) -> dict:
        bot_id = uuid.uuid4()
        upload_id = uuid.uuid4()
        dataset_path = f"datasets/{bot_id}/{upload_id}"

        storage.upload_dataset(test_dataset, dataset_path)

        result = await job_client.create_job(
            entity_id=str(bot_id),
            job_type="train",
            user_id=str(owner_id),
            amount=float(TRAIN_COST),
            data={
                "flow": "create",
                "bot_id": str(bot_id),
                "owner_id": str(owner_id),
                "name": name,
                "model_type": model_type,
                "target": "test",
                "dataset_path": dataset_path,
                "settings": {},
                "old_dataset_path": None,
            },
        )

        return {"job_id": result["job_id"], "bot_id": str(bot_id)}

    async def get_bot(self, bot_id: uuid.UUID) -> asyncpg.Record | None:
        return await self.repo.get_bot(bot_id)

    async def get_bots(self, user_id: uuid.UUID) -> list[asyncpg.Record]:
        return await self.repo.get_bots_by_user(user_id)

    async def update_bot(
        self,
        bot_id: uuid.UUID,
        name: str,
        test_dataset: bytes,
        test_settings: dict | None,
    ) -> dict | None:
        bot = await self.repo.get_bot(bot_id)
        if bot is None:
            return None

        build = await self.repo.get_build(bot_id, "test")
        old_dataset_path = build["dataset_path"] if build else None

        async with self.conn.transaction():
            await self.repo.update_bot(bot_id, name)

        upload_id = uuid.uuid4()
        dataset_path = f"datasets/{bot_id}/{upload_id}"
        storage.upload_dataset(test_dataset, dataset_path)

        current_settings: dict = {}
        if build and build["settings"]:
            raw = build["settings"]
            if isinstance(raw, str):
                try:
                    current_settings = json.loads(raw)
                except Exception:
                    current_settings = {}
            elif isinstance(raw, dict):
                current_settings = raw

        effective_settings = test_settings if test_settings is not None else current_settings

        result = await job_client.create_job(
            entity_id=str(bot_id),
            job_type="train",
            user_id=str(bot["owner_id"]),
            amount=float(TRAIN_COST),
            data={
                "flow": "update",
                "bot_id": str(bot_id),
                "owner_id": str(bot["owner_id"]),
                "model_type": bot["model_type"],
                "target": "test",
                "dataset_path": dataset_path,
                "settings": effective_settings,
                "old_dataset_path": old_dataset_path,
            },
        )

        return {"job_id": result["job_id"]}

    async def delete_bot(self, bot_id: uuid.UUID):
        bot = await self.repo.get_bot(bot_id)
        if bot is None:
            return

        build = await self.repo.get_build(bot_id, "test")
        if build and build["dataset_path"]:
            storage.delete_object(build["dataset_path"])

        await self.repo.delete_bot(bot_id)

    # ── Инференс ──────────────────────────────────────────────────

    async def get_bot_by_api_key(self, api_key: str) -> asyncpg.Record | None:
        try:
            api_key_uuid = uuid.UUID(api_key)
        except ValueError:
            return None
        return await self.repo.get_bot_by_api_key(api_key_uuid)

    async def get_production_build(
        self, bot_id: uuid.UUID
    ) -> asyncpg.Record | None:
        build = await self.repo.get_build(bot_id, "production")
        if build is None or build["version_id"] is None:
            return None
        return build
