"""
RabbitMQ-консьюмер для queue.jobComplete.
При success (flow=create/update) создаёт/обновляет бота и билды в БД, запускает deploy джобу.
При success (flow=deploy, is_test=False) обновляет production build.
При failure удаляет новый датасет из YCS.
"""
import asyncio
import json
import uuid
import aio_pika
from src.config import settings
from src.database import get_pool
from src.repositories.bots import BotRepository
from src import storage, job_client
from src.redis import get_redis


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

        flow = jd.get("flow")

        if flow in ("create", "update"):
            bot_id = uuid.UUID(jd["bot_id"])
            version_id = uuid.UUID(job_id_str)
            owner_id_str = jd.get("owner_id") or str(bot_id)

            async with get_pool().acquire() as conn:
                repo = BotRepository(conn)

                if reason == "success":
                    if flow == "create":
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

                    deploy_result = await job_client.create_job(
                        entity_id=str(bot_id),
                        job_type="deploy",
                        user_id=owner_id_str,
                        amount=0.0,
                        data={
                            "flow": "deploy",
                            "model_id": str(bot_id),
                            "model_type": jd["model_type"],
                            "is_test": True,
                            "version_id": job_id_str,
                            "dataset_path": jd["dataset_path"],
                            "settings": jd["settings"] or {},
                            "owner_id": owner_id_str,
                        },
                    )
                    await get_redis().publish(
                        f"job:{job_id_str}",
                        json.dumps({"type": "set_next", "next_job_id": deploy_result["job_id"]}),
                    )
                    print(f"BotService consumer: job {job_id_str} success, flow={flow}")
                else:
                    await asyncio.to_thread(storage.delete_object, jd["dataset_path"])
                    print(f"BotService consumer: job {job_id_str} {reason}, dataset cleaned up")

        elif flow == "deploy":
            if reason == "success" and not jd.get("is_test", True):
                bot_id = uuid.UUID(jd["model_id"])
                version_id = uuid.UUID(jd["version_id"])
                async with get_pool().acquire() as conn:
                    repo = BotRepository(conn)
                    await repo.update_build_on_success(
                        bot_id=bot_id,
                        target="production",
                        dataset_path=jd["dataset_path"],
                        settings=jd["settings"] or {},
                        version_id=version_id,
                    )
                print(f"BotService consumer: deploy job {job_id_str} success, production build updated")
            else:
                print(f"BotService consumer: deploy job {job_id_str} flow=deploy is_test={jd.get('is_test')} reason={reason} — no DB action")
        else:
            print(f"BotService consumer: unknown flow={flow} for job {job_id_str}")


async def start_consumer() -> None:
    connection = await aio_pika.connect_robust(settings.rabbitmq_url)
    channel = await connection.channel()
    await channel.set_qos(prefetch_count=1)

    queue = await channel.declare_queue("queue.jobComplete", durable=True)
    await queue.consume(_handle_job_complete)

    print("BotService consumer started, waiting for job completions...")
    await asyncio.Future()
