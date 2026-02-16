import uuid
from datetime import datetime
from pydantic import BaseModel


class CreateBotRequest(BaseModel):
    name: str
    model_type: str  # fasttext | bert


class UpdateBotRequest(BaseModel):
    name: str
    model_type: str


class BotBuildResponse(BaseModel):
    id: uuid.UUID
    target: str           # production | test
    dataset_path: str | None
    version_id: uuid.UUID | None
    settings: dict | None
    status: str           # untrained | training | ready | failed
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


class TrainRequest(BaseModel):
    target: str  # production | test


class TrainResponse(BaseModel):
    job_id: str


class InferRequest(BaseModel):
    text: str


class InferResponse(BaseModel):
    intent: str
    confidence: float
