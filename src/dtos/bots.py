import uuid
from datetime import datetime
from pydantic import BaseModel


class BotBuildResponse(BaseModel):
    id: uuid.UUID
    target: str           # production | test
    dataset_path: str | None
    version_id: uuid.UUID | None
    settings: dict | None
    updated_at: datetime


class BotResponse(BaseModel):
    id: uuid.UUID
    owner_id: uuid.UUID
    name: str
    model_type: str
    api_key: uuid.UUID
    created_at: datetime
    updated_at: datetime
    builds: list[BotBuildResponse] = []


class TrainStartedResponse(BaseModel):
    job_id: str
    bot_id: str | None = None


class InferRequest(BaseModel):
    text: str


class InferResponse(BaseModel):
    intent: str
    confidence: float
