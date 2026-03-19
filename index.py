import asyncio
import os
import httpx
import uvicorn
import aio_pika
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from chatbot_common.database import create_pool, run_migrations
from chatbot_common.redis import create_redis
from chatbot_common.job_client import JobClient
from chatbot_common.storage import YandexModelStorage
from src.config import settings
from src.workers.consumer import start_consumer
from src.workers.message_worker import start_message_worker
from src.controllers.bots import router

MIGRATIONS_DIR = os.path.join(os.path.dirname(__file__), "migrations")


@asynccontextmanager
async def lifespan(app: FastAPI):
    pool = await create_pool(settings.bots_database_url)
    redis = await create_redis(settings.redis_url)
    await run_migrations(pool, MIGRATIONS_DIR)

    job_client = JobClient(settings.job_service_url, settings.system_token)
    billing_http = httpx.AsyncClient(
        base_url=settings.billing_service_url,
        headers={"Authorization": f"Bearer {settings.system_token}"},
        timeout=10.0,
    )
    storage = YandexModelStorage(
        endpoint=settings.ycs_endpoint,
        key_id=settings.ycs_key_id,
        key_secret=settings.ycs_key_secret,
        bucket=settings.ycs_bucket,
    )

    connection = await aio_pika.connect_robust(settings.rabbitmq_url)
    channel = await connection.channel()

    app.state.pool = pool
    app.state.redis = redis
    app.state.job_client = job_client
    app.state.billing_http = billing_http
    app.state.storage = storage

    consumer_task = asyncio.create_task(start_consumer(pool, redis, job_client, channel))
    worker_task = asyncio.create_task(start_message_worker(pool))
    yield
    consumer_task.cancel()
    worker_task.cancel()
    await job_client.close()
    await billing_http.aclose()
    await redis.aclose()
    await pool.close()
    await connection.close()


app = FastAPI(lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:9000"],
    allow_methods=["*"],
    allow_headers=["*"],
    allow_credentials=True,
)
app.include_router(router)


@app.get("/health")
def health():
    return {"status": "ok"}


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8002)
