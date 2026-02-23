import asyncio
import json
import aio_pika
from src.config import settings
from src.database import get_pool
from src.repositories.bots import BotRepository


async def start_message_worker():
    connection = await aio_pika.connect_robust(settings.rabbitmq_url)
    channel = await connection.channel()

    while True:
        try:
            async with get_pool().acquire() as conn:
                repo = BotRepository(conn)
                pending = await repo.get_pending_outbox()

                for entry in pending:
                    payload = entry["payload"]
                    if isinstance(payload, str):
                        payload = json.loads(payload)

                    await channel.default_exchange.publish(
                        aio_pika.Message(
                            body=json.dumps(payload).encode(),
                            delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
                        ),
                        routing_key=entry["queue"],
                    )
                    await repo.delete_outbox(entry["id"])

        except Exception as e:
            print(f"BotService MessageWorker error: {e}")

        await asyncio.sleep(2)
