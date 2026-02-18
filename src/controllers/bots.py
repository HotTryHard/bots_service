import uuid
import json
import hashlib
import httpx
from typing import Annotated
from fastapi import APIRouter, HTTPException, UploadFile, File, Form, Depends, Header

from src.auth import require_roles
from src.config import settings
from src.database import get_pool
from src.services.bots import BotService
from src.repositories.bots import BotRepository
from src import job_client
from src.dtos.bots import (
    BotResponse, BotBuildResponse,
    TrainStartedResponse,
    InferRequest, InferResponse,
    TestInstanceStatusResponse,
)
from src.dtos.settings import parse_settings

router = APIRouter()


def _format_build(b) -> dict:
    d = dict(b)
    # settings may be returned as JSON string if codec not registered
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
        "has_api_key": bot["api_key_hash"] is not None,
        "api_key_hint": bot["api_key_hint"],
        "created_at": bot["created_at"],
        "updated_at": bot["updated_at"],
        "builds": [_format_build(b) for b in builds],
    }


def _system_auth_headers() -> dict:
    return {"Authorization": f"Bearer {settings.system_token}"}


# ── CRUD ─────────────────────────────────────────────────────────

@router.post("/", response_model=TrainStartedResponse, status_code=202)
async def create_bot(
    token: Annotated[dict, Depends(require_roles("user"))],
    name: str = Form(...),
    model_type: str = Form(...),
    test_dataset: UploadFile = File(...),
    test_settings: str = Form(default=None),
):
    owner_id = uuid.UUID(token["user_id"])
    test_bytes = await test_dataset.read()

    raw_settings: dict | None = None
    if test_settings is not None:
        try:
            raw_settings = json.loads(test_settings)
        except json.JSONDecodeError:
            raise HTTPException(status_code=400, detail="test_settings must be valid JSON")

    try:
        parsed_settings = parse_settings(model_type, raw_settings)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    async with get_pool().acquire() as conn:
        service = BotService(conn)
        result = await service.create_bot(
            owner_id=owner_id,
            name=name,
            model_type=model_type,
            test_dataset=test_bytes,
            settings=parsed_settings,
        )

    return TrainStartedResponse(job_id=result["job_id"], bot_id=result["bot_id"])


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


@router.put("/{bot_id}", response_model=TrainStartedResponse, status_code=202)
async def update_bot(
    bot_id: uuid.UUID,
    token: Annotated[dict, Depends(require_roles("user"))],
    name: str = Form(...),
    test_dataset: UploadFile = File(...),
    test_settings: str = Form(default=None),
):
    owner_id = uuid.UUID(token["user_id"])
    test_bytes = await test_dataset.read()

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

        if settings_dict is not None:
            try:
                settings_dict = parse_settings(existing["model_type"], settings_dict)
            except ValueError as e:
                raise HTTPException(status_code=400, detail=str(e))

        service = BotService(conn)
        result = await service.update_bot(
            bot_id=bot_id,
            name=name,
            test_dataset=test_bytes,
            test_settings=settings_dict,
        )

    return TrainStartedResponse(job_id=result["job_id"])


@router.post("/{bot_id}/deploy-to-production", response_model=TrainStartedResponse, status_code=202)
async def deploy_to_production(
    bot_id: uuid.UUID,
    token: Annotated[dict, Depends(require_roles("user"))],
):
    owner_id = uuid.UUID(token["user_id"])
    async with get_pool().acquire() as conn:
        repo = BotRepository(conn)
        bot = await repo.get_bot(bot_id)
        if bot is None or bot["owner_id"] != owner_id:
            raise HTTPException(404, "bot_not_found")
        build = await repo.get_build(bot_id, "test")
        if build is None or build["version_id"] is None:
            raise HTTPException(400, "test_model_not_ready")

        settings_val = build["settings"] or {}
        if isinstance(settings_val, str):
            settings_val = json.loads(settings_val)

        try:
            result = await job_client.create_job(
                entity_id=str(bot_id),
                job_type="deploy",
                user_id=str(owner_id),
                amount=0.0,
                data={
                    "flow": "deploy",
                    "model_id": str(bot_id),
                    "model_type": bot["model_type"],
                    "is_test": False,
                    "version_id": str(build["version_id"]),
                    "dataset_path": build["dataset_path"],
                    "settings": settings_val,
                    "owner_id": str(owner_id),
                },
            )
        except Exception:
            raise HTTPException(409, "job_already_running")

    return TrainStartedResponse(job_id=result["job_id"])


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


# ── API key rotation ──────────────────────────────────────────────

@router.post("/{bot_id}/rotate-api-key")
async def rotate_api_key(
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
        plaintext_key = await service.rotate_api_key(bot_id)

    return {"api_key": plaintext_key}


# ── Инференс (публичный, по api_key) ─────────────────────────────

@router.post("/{bot_id}/inference", response_model=InferResponse)
async def inference(
    bot_id: uuid.UUID,
    body: InferRequest,
    x_api_key: Annotated[str, Header()],
):
    async with get_pool().acquire() as conn:
        repo = BotRepository(conn)
        bot = await repo.get_bot(bot_id)
        if bot is None:
            raise HTTPException(status_code=401, detail="invalid_api_key")

        stored_hash = bot["api_key_hash"]
        provided_hash = hashlib.sha256(x_api_key.encode()).hexdigest()
        if stored_hash is None or stored_hash != provided_hash:
            raise HTTPException(status_code=401, detail="invalid_api_key")

        service = BotService(conn)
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


# ── Test instance status ──────────────────────────────────────────

@router.get("/{bot_id}/test-instance/status", response_model=TestInstanceStatusResponse)
async def test_instance_status(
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
        if build is None or build["version_id"] is None:
            raise HTTPException(status_code=400, detail="test_model_not_ready")

        settings_val = build["settings"] or {}
        if isinstance(settings_val, str):
            settings_val = json.loads(settings_val)

    try:
        async with httpx.AsyncClient(base_url=settings.model_router_url) as client:
            response = await client.get(
                f"/test-instance/{bot_id}/loaded",
                headers=_system_auth_headers(),
                timeout=5.0,
            )
            response.raise_for_status()
            loaded = response.json()["loaded"]
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="model_router_unavailable")

    if loaded:
        return TestInstanceStatusResponse(status="ready")

    owner_id_str = str(owner_id)
    try:
        result = await job_client.create_job(
            entity_id=str(bot_id),
            job_type="deploy",
            user_id=owner_id_str,
            amount=0.0,
            data={
                "flow": "deploy",
                "model_id": str(bot_id),
                "model_type": bot["model_type"],
                "is_test": True,
                "version_id": str(build["version_id"]),
                "dataset_path": build["dataset_path"],
                "settings": settings_val,
                "owner_id": owner_id_str,
            },
        )
        return TestInstanceStatusResponse(status="loading", job_id=result["job_id"])
    except Exception:
        # 409: active deploy job already exists
        return TestInstanceStatusResponse(status="loading")


# ── Playground ───────────────────────────────────────────────────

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
        if build is None or build["version_id"] is None:
            raise HTTPException(status_code=400, detail="test_model_not_ready")

    try:
        async with httpx.AsyncClient(base_url=settings.model_router_url) as client:
            response = await client.post(
                "/infer",
                json={
                    "bot_id": str(bot_id),
                    "version_id": str(build["version_id"]),
                    "model_type": bot["model_type"],
                    "is_test": True,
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
