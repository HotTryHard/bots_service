import uuid
from decimal import Decimal
from fastapi import UploadFile
import asyncpg
from src.repositories.bots import BotRepository
from src import storage, job_client
from src.config import settings

TRAIN_COST = Decimal("10.0")  # стоимость обучения — вынести в config если нужно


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
        production_dataset: bytes | None,
        test_dataset: bytes | None,
    ) -> asyncpg.Record:
        async with self.conn.transaction():
            bot = await self.repo.insert_bot(
                owner_id=owner_id,
                name=name,
                model_type=model_type,
            )
            bot_id = bot["id"]

            # Создаём два билда сразу
            await self.repo.insert_build(bot_id, target="production")
            await self.repo.insert_build(bot_id, target="test")

        # Загружаем датасеты в YCS если переданы
        # Делаем после коммита — если YCS упадёт, бот уже создан,
        # датасет можно загрузить через PUT /bots/{id}
        if production_dataset:
            path = f"datasets/{bot_id}/production"
            storage.upload_dataset(production_dataset, path)
            async with self.conn.transaction():
                await self.repo.update_build_dataset(bot_id, "production", path)

        if test_dataset:
            path = f"datasets/{bot_id}/test"
            storage.upload_dataset(test_dataset, path)
            async with self.conn.transaction():
                await self.repo.update_build_dataset(bot_id, "test", path)

        return await self.repo.get_bot(bot_id)

    async def get_bot(self, bot_id: uuid.UUID) -> asyncpg.Record | None:
        return await self.repo.get_bot(bot_id)

    async def get_bots(self, user_id: uuid.UUID) -> list[asyncpg.Record]:
        return await self.repo.get_bots_by_user(user_id)

    async def update_bot(
        self,
        bot_id: uuid.UUID,
        name: str,
        model_type: str,
        production_dataset: bytes | None,
        test_dataset: bytes | None,
    ) -> asyncpg.Record | None:
        bot = await self.repo.get_bot(bot_id)
        if bot is None:
            return None

        async with self.conn.transaction():
            updated = await self.repo.update_bot(bot_id, name, model_type)

        if production_dataset:
            path = f"datasets/{bot_id}/production"
            storage.upload_dataset(production_dataset, path)
            async with self.conn.transaction():
                await self.repo.update_build_dataset(bot_id, "production", path)

        if test_dataset:
            path = f"datasets/{bot_id}/test"
            storage.upload_dataset(test_dataset, path)
            async with self.conn.transaction():
                await self.repo.update_build_dataset(bot_id, "test", path)

        return updated

    async def delete_bot(self, bot_id: uuid.UUID):
        bot = await self.repo.get_bot(bot_id)
        if bot is None:
            return

        # Удаляем датасеты из YCS
        storage.delete_object(f"datasets/{bot_id}/production")
        storage.delete_object(f"datasets/{bot_id}/test")

        # CASCADE удалит bot_builds автоматически
        await self.repo.delete_bot(bot_id)

    # ── Обучение ──────────────────────────────────────────────────

    async def train(
        self,
        bot_id: uuid.UUID,
        target: str,
        user_id: uuid.UUID,
    ) -> str:
        bot = await self.repo.get_bot(bot_id)
        if bot is None:
            raise ValueError("bot_not_found")

        build = await self.repo.get_build(bot_id, target)
        if build is None:
            raise ValueError("build_not_found")

        if build["dataset_path"] is None:
            raise ValueError("dataset_not_uploaded")

        if build["status"] == "training":
            raise ValueError("already_training")

        # Создаём джобу в job_service
        result = await job_client.create_job(
            entity_id=str(bot_id),
            job_type="train",
            user_id=str(user_id),
            amount=float(TRAIN_COST),
            data={
                "bot_id": str(bot_id),
                "target": target,
                "dataset_path": build["dataset_path"],
                "model_type": bot["model_type"],
            },
        )

        job_id = uuid.UUID(result["job_id"])
        await self.repo.update_build_training(bot_id, target, job_id)

        return result["job_id"]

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
        if build is None or build["status"] != "ready":
            return None
        return build