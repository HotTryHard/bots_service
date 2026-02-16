"""
RabbitMQ-консьюмер для queue.jobComplete.
При success создаёт/обновляет бота и билды в БД, публикует queue.deployModel.
При failure удаляет новый датасет из YCS.
"""
import asyncio
import json
import uuid
import aio_pika
from src.config import settings
from src.database import get_pool
from src.repositories.bots import BotRepository
from src.rabbitmq import publish_deploy_model
from src import storage, job_client


async def _handle_job_complete(message: aio_pika.IncomingMessage) -> None:
    async with message.process():
        msg = json.loads(message.body)
        job_id_str: str = msg["job_id"]
        reason: str = msg["reason"]

        try:
            job = await job_client.get_job(job_id_str)
        except Exception as e:
            print(f"BotService consumer: failed to fetch job {job_id_str}: {e}")
            return

        jd = job.get("data")
        if not jd:
            print(f"BotService consumer: job {job_id_str} has no data")
            return

        bot_id = uuid.UUID(jd["bot_id"])
        version_id = uuid.UUID(job_id_str)

        async with get_pool().acquire() as conn:
            repo = BotRepository(conn)

            if reason == "success":
                if jd["flow"] == "create":
                    await repo.insert_bot_with_builds(
                        bot_id=bot_id,
                        owner_id=uuid.UUID(jd["owner_id"]),
                        name=jd["name"],
                        model_type=jd["model_type"],
                        test_dataset_path=jd["dataset_path"],
                        test_settings=jd["settings"] or {},
                        test_version_id=version_id,
                    )
                else:  # update
                    if jd.get("old_dataset_path"):
                        await asyncio.to_thread(storage.delete_object, jd["old_dataset_path"])
                    await repo.update_build_on_success(
                        bot_id=bot_id,
                        target=jd["target"],
                        dataset_path=jd["dataset_path"],
                        settings=jd["settings"] or {},
                        version_id=version_id,
                    )

                await publish_deploy_model({
                    "model_id": str(bot_id),
                    "model_type": jd["model_type"],
                    "is_test": True,
                    "version_id": job_id_str,
                    "settings": jd["settings"] or {},
                })
                print(f"BotService consumer: job {job_id_str} success, flow={jd['flow']}")
            else:
                await asyncio.to_thread(storage.delete_object, jd["dataset_path"])
                print(f"BotService consumer: job {job_id_str} {reason}, dataset cleaned up")


async def start_consumer() -> None:
    connection = await aio_pika.connect_robust(settings.rabbitmq_url)
    channel = await connection.channel()
    await channel.set_qos(prefetch_count=1)

    queue = await channel.declare_queue("queue.jobComplete", durable=True)
    await queue.consume(_handle_job_complete)

    print("BotService consumer started, waiting for job completions...")
    await asyncio.Future()
