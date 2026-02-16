"""
RabbitMQ-консьюмер для queue.jobComplete.
Обновляет статус билда и публикует queue.deployModel для test-моделей.
"""
import asyncio
import json
import uuid
import aio_pika
from src.config import settings
from src.database import get_pool
from src.repositories.bots import BotRepository
from src.rabbitmq import publish_deploy_model


async def _handle_job_complete(message: aio_pika.IncomingMessage) -> None:
    async with message.process():
        data = json.loads(message.body)
        job_id_str: str = data["job_id"]
        reason: str = data["reason"]

        try:
            version_id = uuid.UUID(job_id_str)
        except ValueError:
            print(f"BotService consumer: invalid job_id format: {job_id_str}")
            return

        async with get_pool().acquire() as conn:
            repo = BotRepository(conn)
            build = await repo.get_build_by_version_id(version_id)
            if build is None:
                print(f"BotService consumer: no build found for version_id={job_id_str}")
                return

            status = "ready" if reason == "success" else "failed"
            await repo.update_build_status(build["bot_id"], build["target"], status)
            print(f"BotService consumer: build {build['bot_id']}/{build['target']} → {status}")

            if build["target"] == "test" and reason == "success":
                raw_settings = build["settings"]
                if isinstance(raw_settings, str):
                    try:
                        build_settings = json.loads(raw_settings)
                    except Exception:
                        build_settings = {}
                elif isinstance(raw_settings, dict):
                    build_settings = raw_settings
                else:
                    build_settings = {}

                await publish_deploy_model({
                    "model_id": str(build["bot_id"]),
                    "model_type": build["model_type"],
                    "is_test": True,
                    "version_id": job_id_str,
                    "settings": build_settings,
                })


async def start_consumer() -> None:
    connection = await aio_pika.connect_robust(settings.rabbitmq_url)
    channel = await connection.channel()
    await channel.set_qos(prefetch_count=1)

    queue = await channel.declare_queue("queue.jobComplete", durable=True)
    await queue.consume(_handle_job_complete)

    print("BotService consumer started, waiting for job completions...")
    await asyncio.Future()
