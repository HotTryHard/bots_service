import asyncio
import json
import uuid
import aio_pika
from chatbot_common.job_client import JobClient
from src.repositories.bots import BotRepository

MAX_RETRIES = 3


async def start_consumer(pool, redis, job_client: JobClient, channel: aio_pika.Channel) -> None:
    await channel.set_qos(prefetch_count=1)

    dlx = await channel.declare_exchange("dlx", type="direct", durable=True)

    job_complete_exchange = await channel.declare_exchange(
        "job.complete", type="fanout", durable=True
    )

    jc_queue = await channel.declare_queue("queue.jobComplete", durable=True, arguments={
        "x-dead-letter-exchange": "dlx",
        "x-dead-letter-routing-key": "queue.jobComplete.dlq",
    })
    await jc_queue.bind(job_complete_exchange)
    dlq = await channel.declare_queue("queue.jobComplete.dlq", durable=True)
    await dlq.bind(dlx, routing_key="queue.jobComplete.dlq")

    async def handle_job_complete(message: aio_pika.IncomingMessage) -> None:
        async with message.process(ignore_processed=True):
            headers = dict(message.headers or {})
            retry_count = int(headers.get("x-retry-count", 0))
            job_id_str = None
            try:
                msg = json.loads(message.body)
                job_id_str: str = msg["job_id"]
                reason: str = msg["reason"]

                try:
                    job = await job_client.getJobStatus(job_id_str)
                except Exception as e:
                    print(f"BotService consumer: failed to fetch job {job_id_str}: {e}")
                    await message.ack()
                    return

                jd = job.get("data")
                if not jd:
                    print(f"BotService consumer: job {job_id_str} has no data")
                    await message.ack()
                    return

                flow = jd.get("flow")

                if flow in ("create", "update"):
                    bot_id = uuid.UUID(jd["bot_id"])
                    version_id = uuid.UUID(job_id_str)
                    owner_id_str = jd.get("owner_id") or str(bot_id)

                    async with pool.acquire() as conn:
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
                            else:
                                await repo.update_build_on_success(
                                    bot_id=bot_id,
                                    target=jd["target"],
                                    dataset_path=jd["dataset_path"],
                                    settings=jd["settings"] or {},
                                    version_id=version_id,
                                )

                            deploy_result = await job_client.createJob(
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
                            await redis.publish(
                                f"job:{job_id_str}",
                                json.dumps({"type": "set_next", "next_job_id": deploy_result["job_id"]}),
                            )
                            print(f"BotService consumer: job {job_id_str} success, flow={flow}")
                        else:
                            print(f"BotService consumer: job {job_id_str} {reason}, dataset cleaned up")

                elif flow == "deploy":
                    if reason == "success" and not jd.get("is_test", True):
                        bot_id = uuid.UUID(jd["model_id"])
                        version_id = uuid.UUID(jd["version_id"])
                        async with pool.acquire() as conn:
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

                await message.ack()
            except Exception as e:
                print(f"[consumer] handle_job_complete error (job={job_id_str}, attempt {retry_count + 1}/3): {e}")
                if retry_count < MAX_RETRIES:
                    headers["x-retry-count"] = retry_count + 1
                    await channel.default_exchange.publish(
                        aio_pika.Message(
                            body=message.body,
                            headers=headers,
                            delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
                        ),
                        routing_key="queue.jobComplete",
                    )
                    await message.ack()
                else:
                    print(f"[consumer] handle_job_complete exhausted retries for job={job_id_str}, sending to DLQ")
                    await message.nack(requeue=False)

    await jc_queue.consume(handle_job_complete)

    print("BotService consumer started, waiting for job completions...")
    await asyncio.Future()
