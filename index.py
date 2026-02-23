import asyncio
import uvicorn
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from src.database import create_pool, close_pool
from src.migrate import run_migrations
from src.job_client import create_client, close_client
from src import billing_client
from src.rabbitmq import init_rabbitmq
from src.redis import init_redis, close_redis
from src.workers.consumer import start_consumer
from src.workers.message_worker import start_message_worker
from src.controllers.bots import router


@asynccontextmanager
async def lifespan(app: FastAPI):
    await create_pool()
    await run_migrations()
    await create_client()
    await billing_client.create_client()
    await init_redis()
    await init_rabbitmq()
    consumer_task = asyncio.create_task(start_consumer())
    message_worker_task = asyncio.create_task(start_message_worker())
    yield
    consumer_task.cancel()
    message_worker_task.cancel()
    await close_redis()
    await close_client()
    await billing_client.close_client()
    await close_pool()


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
