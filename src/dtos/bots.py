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
    has_api_key: bool
    api_key_hint: str | None
    created_at: datetime
    updated_at: datetime
    builds: list[BotBuildResponse] = []


class TrainStartedResponse(BaseModel):
    job_id: str
    bot_id: str | None = None


class InferRequest(BaseModel):
    text: str
    is_test: bool = False


class AnswerItem(BaseModel):
    tag: str
    name: str
    response: str
    weight: float
    exact: bool
    is_probable_option: bool


class InferResponse(BaseModel):
    answers: list[AnswerItem]


class DeployStartedResponse(BaseModel):
    status: str          # "loading"
    job_id: str | None = None
