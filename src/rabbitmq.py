"""
RabbitMQ для BotService.
"""
import aio_pika
from src.config import settings

_channel: aio_pika.abc.AbstractChannel | None = None


async def init_rabbitmq() -> None:
    global _channel
    connection = await aio_pika.connect_robust(settings.rabbitmq_url)
    _channel = await connection.channel()
    print("BotService RabbitMQ connected")
