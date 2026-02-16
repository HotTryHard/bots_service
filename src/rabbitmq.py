"""
RabbitMQ для BotService:
- Публикует: queue.deployModel (→ ModelDeployer)
"""
import json
import aio_pika
from src.config import settings

_channel: aio_pika.abc.AbstractChannel | None = None


async def init_rabbitmq() -> None:
    global _channel
    connection = await aio_pika.connect_robust(settings.rabbitmq_url)
    _channel = await connection.channel()
    await _channel.declare_queue("queue.deployModel", durable=True)
    print("BotService RabbitMQ connected")


async def publish_deploy_model(data: dict) -> None:
    body = json.dumps(data).encode()
    msg = aio_pika.Message(body=body, delivery_mode=aio_pika.DeliveryMode.PERSISTENT)
    await _channel.default_exchange.publish(msg, routing_key="queue.deployModel")
    print(f"Published queue.deployModel: {data}")
