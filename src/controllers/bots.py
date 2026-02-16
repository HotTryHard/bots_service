import uuid
import json
import httpx
from typing import Annotated
from fastapi import APIRouter, HTTPException, UploadFile, File, Form, Depends, Header

from src.auth import require_roles
from src.config import settings
from src.database import get_pool
from src.services.bots import BotService
from src.repositories.bots import BotRepository
from src.dtos.bots import (
    BotResponse, BotBuildResponse,
    TrainRequest, TrainResponse,
    InferRequest, InferResponse,
)

router = APIRouter()


def _format_build(b) -> dict:
    d = dict(b)
    # settings may be returned as JSON string by asyncpg if codec not registered
    if isinstance(d.get("settings"), str):
        try:
            d["settings"] = json.loads(d["settings"])
        except Exception:
            d["settings"] = None
    return d


def _format_bot(bot, builds) -> dict:
    return {
        "id": bot["id"],
        "owner_id": bot["owner_id"],
        "name": bot["name"],
        "model_type": bot["model_type"],
        "api_key": bot["api_key"],
        "created_at": bot["created_at"],
        "updated_at": bot["updated_at"],
        "builds": [_format_build(b) for b in builds],
    }


def _system_auth_headers() -> dict:
    return {"Authorization": f"Bearer {settings.system_token}"}


# ── CRUD ─────────────────────────────────────────────────────────

@router.post("/", response_model=BotResponse, status_code=201)
async def create_bot(
    token: Annotated[dict, Depends(require_roles("user"))],
    name: str = Form(...),
    model_type: str = Form(...),
    test_dataset: UploadFile | None = File(default=None),
):
    owner_id = uuid.UUID(token["user_id"])
    test_bytes = await test_dataset.read() if test_dataset else None

    async with get_pool().acquire() as conn:
        service = BotService(conn)
        bot = await service.create_bot(
            owner_id=owner_id,
            name=name,
            model_type=model_type,
            test_dataset=test_bytes,
        )
        repo = BotRepository(conn)
        builds = await repo.get_builds(bot["id"])

    return _format_bot(bot, builds)


@router.get("/", response_model=list[BotResponse])
async def get_bots(token: Annotated[dict, Depends(require_roles("user"))]):
    owner_id = uuid.UUID(token["user_id"])
    async with get_pool().acquire() as conn:
        service = BotService(conn)
        repo = BotRepository(conn)
        bots = await service.get_bots(owner_id)
        result = []
        for bot in bots:
            builds = await repo.get_builds(bot["id"])
            result.append(_format_bot(bot, builds))
    return result


@router.get("/{bot_id}", response_model=BotResponse)
async def get_bot(
    bot_id: uuid.UUID,
    token: Annotated[dict, Depends(require_roles("user"))],
):
    owner_id = uuid.UUID(token["user_id"])
    async with get_pool().acquire() as conn:
        repo = BotRepository(conn)
        bot = await repo.get_bot(bot_id)
        if bot is None or bot["owner_id"] != owner_id:
            raise HTTPException(status_code=404, detail="bot_not_found")
        builds = await repo.get_builds(bot_id)
    return _format_bot(bot, builds)


@router.put("/{bot_id}", response_model=BotResponse)
async def update_bot(
    bot_id: uuid.UUID,
    token: Annotated[dict, Depends(require_roles("user"))],
    name: str = Form(...),
    model_type: str = Form(...),
    test_dataset: UploadFile | None = File(default=None),
    test_settings: str = Form(default=None),
):
    owner_id = uuid.UUID(token["user_id"])
    test_bytes = await test_dataset.read() if test_dataset else None

    settings_dict = None
    if test_settings is not None:
        try:
            settings_dict = json.loads(test_settings)
        except json.JSONDecodeError:
            raise HTTPException(status_code=400, detail="test_settings must be valid JSON")

    async with get_pool().acquire() as conn:
        repo = BotRepository(conn)
        existing = await repo.get_bot(bot_id)
        if existing is None or existing["owner_id"] != owner_id:
            raise HTTPException(status_code=404, detail="bot_not_found")

        service = BotService(conn)
        bot = await service.update_bot(
            bot_id=bot_id,
            name=name,
            model_type=model_type,
            test_dataset=test_bytes,
            test_settings=settings_dict,
        )
        builds = await repo.get_builds(bot_id)

    return _format_bot(bot, builds)


@router.delete("/{bot_id}", status_code=204)
async def delete_bot(
    bot_id: uuid.UUID,
    token: Annotated[dict, Depends(require_roles("user"))],
):
    owner_id = uuid.UUID(token["user_id"])
    async with get_pool().acquire() as conn:
        repo = BotRepository(conn)
        bot = await repo.get_bot(bot_id)
        if bot is None or bot["owner_id"] != owner_id:
            raise HTTPException(status_code=404, detail="bot_not_found")

        service = BotService(conn)
        await service.delete_bot(bot_id)


# ── Обучение ─────────────────────────────────────────────────────

@router.post("/{bot_id}/train", response_model=TrainResponse, status_code=202)
async def train_bot(
    bot_id: uuid.UUID,
    body: TrainRequest,
    token: Annotated[dict, Depends(require_roles("user"))],
):
    if body.target == "production":
        raise HTTPException(status_code=403, detail="production_build_is_immutable")

    if body.target != "test":
        raise HTTPException(status_code=400, detail="target must be test")

    owner_id = uuid.UUID(token["user_id"])
    async with get_pool().acquire() as conn:
        repo = BotRepository(conn)
        bot = await repo.get_bot(bot_id)
        if bot is None or bot["owner_id"] != owner_id:
            raise HTTPException(status_code=404, detail="bot_not_found")

        service = BotService(conn)
        try:
            job_id = await service.train(
                bot_id=bot_id,
                user_id=owner_id,
            )
        except ValueError as e:
            code = 409 if str(e) in ("already_training", "job_already_running") else 400
            raise HTTPException(status_code=code, detail=str(e))

    return TrainResponse(job_id=job_id)


# ── Инференс (публичный, по api_key) ─────────────────────────────

@router.post("/{bot_id}/inference", response_model=InferResponse)
async def inference(
    bot_id: uuid.UUID,
    body: InferRequest,
    x_api_key: Annotated[str, Header()],
):
    async with get_pool().acquire() as conn:
        service = BotService(conn)

        bot = await service.get_bot_by_api_key(x_api_key)
        if bot is None or bot["id"] != bot_id:
            raise HTTPException(status_code=401, detail="invalid_api_key")

        build = await service.get_production_build(bot_id)
        if build is None:
            raise HTTPException(status_code=400, detail="model_not_ready")

    try:
        async with httpx.AsyncClient(base_url=settings.model_router_url) as client:
            response = await client.post(
                "/infer",
                json={
                    "bot_id": str(bot_id),
                    "version_id": str(build["version_id"]),
                    "text": body.text,
                },
                headers=_system_auth_headers(),
                timeout=5.0,
            )
            response.raise_for_status()
            result = response.json()
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="model_router_unavailable")

    return InferResponse(
        intent=result["intent"],
        confidence=result["confidence"],
    )


# ── Playground ───────────────────────────────────────────────────

@router.post("/{bot_id}/playground/start")
async def playground_start(
    bot_id: uuid.UUID,
    token: Annotated[dict, Depends(require_roles("user"))],
):
    owner_id = uuid.UUID(token["user_id"])
    async with get_pool().acquire() as conn:
        repo = BotRepository(conn)
        bot = await repo.get_bot(bot_id)
        if bot is None or bot["owner_id"] != owner_id:
            raise HTTPException(status_code=404, detail="bot_not_found")

        build = await repo.get_build(bot_id, "test")
        if build is None or build["status"] != "ready":
            raise HTTPException(status_code=400, detail="test_model_not_ready")

    try:
        async with httpx.AsyncClient(base_url=settings.model_router_url) as client:
            response = await client.post(
                "/start-test-instance",
                json={"bot_id": str(bot_id), "version_id": str(build["version_id"])},
                headers=_system_auth_headers(),
                timeout=10.0,
            )
            response.raise_for_status()
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="model_router_unavailable")

    return {"success": True}


@router.post("/{bot_id}/playground/stop")
async def playground_stop(
    bot_id: uuid.UUID,
    token: Annotated[dict, Depends(require_roles("user"))],
):
    owner_id = uuid.UUID(token["user_id"])
    async with get_pool().acquire() as conn:
        repo = BotRepository(conn)
        bot = await repo.get_bot(bot_id)
        if bot is None or bot["owner_id"] != owner_id:
            raise HTTPException(status_code=404, detail="bot_not_found")

    try:
        async with httpx.AsyncClient(base_url=settings.model_router_url) as client:
            response = await client.post(
                "/stop-test-instance",
                json={"bot_id": str(bot_id)},
                headers=_system_auth_headers(),
                timeout=5.0,
            )
            response.raise_for_status()
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="model_router_unavailable")

    return {"success": True}


@router.post("/{bot_id}/playground/infer", response_model=InferResponse)
async def playground_infer(
    bot_id: uuid.UUID,
    body: InferRequest,
    token: Annotated[dict, Depends(require_roles("user"))],
):
    owner_id = uuid.UUID(token["user_id"])
    async with get_pool().acquire() as conn:
        repo = BotRepository(conn)
        bot = await repo.get_bot(bot_id)
        if bot is None or bot["owner_id"] != owner_id:
            raise HTTPException(status_code=404, detail="bot_not_found")

        build = await repo.get_build(bot_id, "test")
        if build is None or build["status"] != "ready":
            raise HTTPException(status_code=400, detail="test_model_not_ready")

    try:
        async with httpx.AsyncClient(base_url=settings.model_router_url) as client:
            response = await client.post(
                "/infer-test",
                json={
                    "bot_id": str(bot_id),
                    "version_id": str(build["version_id"]),
                    "text": body.text,
                },
                headers=_system_auth_headers(),
                timeout=5.0,
            )
            response.raise_for_status()
            result = response.json()
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="model_router_unavailable")

    return InferResponse(
        intent=result["intent"],
        confidence=result["confidence"],
    )
