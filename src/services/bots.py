import logging
import uuid
import json
import hashlib
from decimal import Decimal
import asyncpg
from src.repositories.bots import BotRepository
from chatbot_common.job_client import JobClient
from chatbot_common.storage import FilesStorage

logger = logging.getLogger(__name__)

TRAIN_COST = Decimal("10.0")


class BotService:

    def __init__(self, conn: asyncpg.Connection, job_client: JobClient, storage: FilesStorage):
        self.conn = conn
        self.repo = BotRepository(conn)
        self.job_client = job_client
        self.storage = storage

    # ── CRUD ботов ────────────────────────────────────────────────

    async def create_bot(
        self,
        owner_id: uuid.UUID,
        name: str,
        model_type: str,
        test_dataset: bytes,
        settings: dict,
    ) -> dict:
        bot_id = uuid.uuid4()
        upload_id = uuid.uuid4()
        dataset_path = f"datasets/{bot_id}/{upload_id}"

        await self.storage.saveFile(dataset_path, test_dataset)

        # Для нового бота version_id = 1 (первая версия нового bot_id).
        # Коллизий нет: каждый create генерирует новый bot_id.
        version_id = 1

        result = await self.job_client.createJob(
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
                "settings": settings,
                "version_id": version_id,
                "old_dataset_path": None,
            },
            is_chain=True,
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
        test_dataset: bytes | None,
        test_settings: dict | None,
    ) -> dict | None:
        bot = await self.repo.get_bot(bot_id)
        if bot is None:
            return None

        build = await self.repo.get_build(bot_id, "test")
        old_dataset_path = build["dataset_path"] if build else None

        async with self.conn.transaction():
            await self.repo.update_bot(bot_id, name)

        if test_dataset is not None:
            upload_id = uuid.uuid4()
            dataset_path = f"datasets/{bot_id}/{upload_id}"
            await self.storage.saveFile(dataset_path, test_dataset)
        else:
            if not old_dataset_path:
                return {"error": "dataset_required"}
            dataset_path = old_dataset_path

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

        # Атомарный инкремент: гарантирует уникальность даже при гонке запросов.
        # Job_service дополнительно блокирует параллельные джобы на один bot_id.
        version_id = await self.repo.next_version(bot_id)

        result = await self.job_client.createJob(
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
                "version_id": version_id,
                "old_dataset_path": old_dataset_path,
            },
            is_chain=True,
        )

        return {"job_id": result["job_id"]}

    async def delete_bot(self, bot_id: uuid.UUID):
        bot = await self.repo.get_bot(bot_id)
        if bot is None:
            return

        builds = await self.repo.get_builds(bot_id)

        try:
            active_jobs = await self.job_client.getActiveJobs(str(bot_id))
            for job in active_jobs:
                try:
                    await self.job_client.cancelJob(str(job["job_id"]))
                except Exception as e:
                    logger.warning("delete_bot: failed to cancel job %s: %s", job["job_id"], e)
        except Exception as e:
            logger.warning("delete_bot: failed to fetch active jobs for bot %s: %s", bot_id, e)

        async with self.storage._client() as s3:
            for build in builds:
                if build["dataset_path"]:
                    await s3.delete_object(
                        Bucket=self.storage.ycs_bucket, Key=build["dataset_path"]
                    )
                if build["version_id"]:
                    await s3.delete_object(
                        Bucket=self.storage.ycs_bucket,
                        Key=f"model_{build['version_id']}.bin",
                    )

        all_builds = [
            {
                "is_test": build["target"] == "test",
                "version_id": build["version_id"],
            }
            for build in builds
        ]

        async with self.repo.conn.transaction():
            await self.repo.insert_outbox("queue.deleteModel", {
                "model_id": str(bot_id),
                "model_type": bot["model_type"],
                "builds": all_builds,
            })
            await self.repo.delete_bot(bot_id)

    # ── API key ────────────────────────────────────────────────────

    async def rotate_api_key(self, bot_id: uuid.UUID) -> str:
        key = uuid.uuid4().hex
        key_hash = hashlib.sha256(key.encode()).hexdigest()
        key_hint = key[:8]
        await self.repo.update_api_key(bot_id, key_hash, key_hint)
        return key

    # ── Инференс ──────────────────────────────────────────────────

    async def get_production_build(
        self, bot_id: uuid.UUID
    ) -> asyncpg.Record | None:
        build = await self.repo.get_build(bot_id, "production")
        if build is None or build["version_id"] is None:
            return None
        return build

    async def get_all_production_models(self) -> list[dict]:
        rows = await self.repo.get_all_production_builds()
        return [
            {
                "model_id": str(row["bot_id"]),
                "version_id": row["version_id"],
                "model_type": row["model_type"],
                "settings": row["settings"] or {},
                "dataset_path": row["dataset_path"] or "",
            }
            for row in rows
        ]
