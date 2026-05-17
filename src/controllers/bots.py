import io
import uuid
import json
import logging
import hashlib
from collections import defaultdict

import httpx
import jwt as pyjwt
import openpyxl
from typing import Annotated, Optional
from fastapi import APIRouter, HTTPException, UploadFile, File, Form, Depends, Header, Request
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from fastapi.responses import JSONResponse

from chatbot_common.auth import require_roles
from src.config import settings
from src.services.bots import BotService
from src.repositories.bots import BotRepository
from src.dtos.bots import (
    BotResponse, BotBuildResponse,
    TrainStartedResponse,
    InferRequest, InferResponse,
    DeployStartedResponse,
    AnswerItem
)
from src.dtos.settings import parse_settings

router = APIRouter()

logger = logging.getLogger("bots.billing")
logger.setLevel(logging.INFO)


def _excel_to_dataset_json(file_bytes: bytes) -> bytes:
    """
    Конвертирует Excel-файл (2 листа) в универсальный JSON-формат датасета:
      {"intents": [{"tag", "name", "patterns", "responses"}]}

    Лист 1: колонки 'text', 'label' — паттерны.
    Лист 2: колонки 'tag', 'name', 'response' — описания и ответы (одна строка = один response).
    """
    wb = openpyxl.load_workbook(io.BytesIO(file_bytes), read_only=True, data_only=True)

    # ── Лист 1: patterns ──────────────────────────────────────────
    ws1 = wb.worksheets[0]
    rows1 = iter(ws1.rows)
    try:
        header1 = [str(c.value).strip().lower() if c.value is not None else "" for c in next(rows1)]
    except StopIteration:
        raise ValueError("Лист 1 пустой")

    def _col(header, name):
        try:
            return header.index(name)
        except ValueError:
            raise ValueError(f"Колонка '{name}' не найдена на листе 1")

    text_idx = _col(header1, "text")
    label_idx = _col(header1, "label")

    patterns_by_tag: dict[str, list[str]] = defaultdict(list)
    for row in rows1:
        text_val = row[text_idx].value
        label_val = row[label_idx].value
        if text_val is None or label_val is None:
            continue
        text = str(text_val).strip().replace("\n", " ").replace("\r", " ")
        tag = str(label_val).strip()
        if text and tag:
            patterns_by_tag[tag].append(text)

    if not patterns_by_tag:
        raise ValueError("Лист 1 не содержит валидных строк")

    # ── Лист 2: names + responses ─────────────────────────────────
    names_by_tag: dict[str, str] = {}
    responses_by_tag: dict[str, list[str]] = defaultdict(list)

    if len(wb.worksheets) >= 2:
        ws2 = wb.worksheets[1]
        rows2 = iter(ws2.rows)
        try:
            header2 = [str(c.value).strip().lower() if c.value is not None else "" for c in next(rows2)]
        except StopIteration:
            header2 = []

        if header2:
            def _col2(name):
                try:
                    return header2.index(name)
                except ValueError:
                    return None

            tag2_idx = _col2("tag")
            name2_idx = _col2("name")
            resp2_idx = _col2("response")

            if tag2_idx is not None:
                for row in rows2:
                    tag_val = row[tag2_idx].value if tag2_idx < len(row) else None
                    if tag_val is None:
                        continue
                    tag = str(tag_val).strip()
                    if not tag:
                        continue
                    if name2_idx is not None and name2_idx < len(row) and row[name2_idx].value:
                        names_by_tag[tag] = str(row[name2_idx].value).strip()
                    if resp2_idx is not None and resp2_idx < len(row) and row[resp2_idx].value:
                        resp = str(row[resp2_idx].value).strip()
                        if resp:
                            responses_by_tag[tag].append(resp)

    # ── Сборка JSON ───────────────────────────────────────────────
    intents = []
    for tag, patterns in patterns_by_tag.items():
        intents.append({
            "tag": tag,
            "name": names_by_tag.get(tag, tag),
            "patterns": patterns,
            "responses": responses_by_tag.get(tag, []),
        })

    return json.dumps({"intents": intents}, ensure_ascii=False, indent=2).encode("utf-8")


_MODEL_TYPE_TO_BOT_TYPE: dict[str, int] = {
    "fasttext": 3,
}


def _format_build(b) -> dict:
    d = dict(b)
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
    request: Request,
    token: Annotated[dict, Depends(require_roles("user"))],
    name: str = Form(...),
    model_type: str = Form(...),
    test_dataset: UploadFile = File(...),
    test_settings: str = Form(default=None),
):
    owner_id = uuid.UUID(token["user_id"])
    test_bytes = await test_dataset.read()

    try:
        test_bytes = _excel_to_dataset_json(test_bytes)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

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

    async with request.app.state.pool.acquire() as conn:
        service = BotService(conn, request.app.state.job_client, request.app.state.storage)
        result = await service.create_bot(
            owner_id=owner_id,
            name=name,
            model_type=model_type,
            test_dataset=test_bytes,
            settings=parsed_settings,
        )

    return TrainStartedResponse(job_id=result["job_id"], bot_id=result["bot_id"])


@router.get("/", response_model=list[BotResponse])
async def get_bots(
    request: Request,
    token: Annotated[dict, Depends(require_roles("user"))],
):
    owner_id = uuid.UUID(token["user_id"])
    async with request.app.state.pool.acquire() as conn:
        service = BotService(conn, request.app.state.job_client, request.app.state.storage)
        repo = BotRepository(conn)
        bots = await service.get_bots(owner_id)
        result = []
        for bot in bots:
            builds = await repo.get_builds(bot["id"])
            result.append(_format_bot(bot, builds))
    return result


@router.get("/{bot_id}", response_model=BotResponse)
async def get_bot(
    request: Request,
    bot_id: uuid.UUID,
    token: Annotated[dict, Depends(require_roles("user"))],
):
    owner_id = uuid.UUID(token["user_id"])
    async with request.app.state.pool.acquire() as conn:
        repo = BotRepository(conn)
        bot = await repo.get_bot(bot_id)
        if bot is None or bot["owner_id"] != owner_id:
            raise HTTPException(status_code=404, detail="bot_not_found")
        builds = await repo.get_builds(bot_id)
    return _format_bot(bot, builds)


@router.get("/{bot_id}/dataset-info")
async def get_dataset_info(
    request: Request,
    bot_id: uuid.UUID,
    token: Annotated[dict, Depends(require_roles("user"))],
):
    owner_id = uuid.UUID(token["user_id"])
    async with request.app.state.pool.acquire() as conn:
        repo = BotRepository(conn)
        bot = await repo.get_bot(bot_id)
        if bot is None or bot["owner_id"] != owner_id:
            raise HTTPException(status_code=404, detail="bot_not_found")
        build = await repo.get_build(bot_id, "test")

    if build is None or not build["dataset_path"]:
        return {"intent_count": 0, "pattern_count": 0}

    try:
        raw = await request.app.state.storage.readFile(build["dataset_path"])
        data = json.loads(raw)
        intents = data.get("intents", [])
        pattern_count = sum(len(i.get("patterns", [])) for i in intents)
        return {"intent_count": len(intents), "pattern_count": pattern_count}
    except Exception:
        return {"intent_count": 0, "pattern_count": 0}


@router.put("/{bot_id}", response_model=TrainStartedResponse, status_code=202)
async def update_bot(
    request: Request,
    bot_id: uuid.UUID,
    token: Annotated[dict, Depends(require_roles("user"))],
    name: str = Form(...),
    test_dataset: Optional[UploadFile] = File(None),
    test_settings: str = Form(default=None),
):
    owner_id = uuid.UUID(token["user_id"])

    test_bytes: bytes | None = None
    if test_dataset is not None:
        raw_bytes = await test_dataset.read()
        try:
            test_bytes = _excel_to_dataset_json(raw_bytes)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))

    settings_dict = None
    if test_settings is not None:
        try:
            settings_dict = json.loads(test_settings)
        except json.JSONDecodeError:
            raise HTTPException(status_code=400, detail="test_settings must be valid JSON")

    async with request.app.state.pool.acquire() as conn:
        repo = BotRepository(conn)
        existing = await repo.get_bot(bot_id)
        if existing is None or existing["owner_id"] != owner_id:
            raise HTTPException(status_code=404, detail="bot_not_found")

        if settings_dict is not None:
            try:
                settings_dict = parse_settings(existing["model_type"], settings_dict)
            except ValueError as e:
                raise HTTPException(status_code=400, detail=str(e))

        service = BotService(conn, request.app.state.job_client, request.app.state.storage)
        result = await service.update_bot(
            bot_id=bot_id,
            name=name,
            test_dataset=test_bytes,
            test_settings=settings_dict,
        )
        if result is None:
            raise HTTPException(status_code=404, detail="bot_not_found")
        if "error" in result:
            raise HTTPException(status_code=400, detail=result["error"])

    return TrainStartedResponse(job_id=result["job_id"])


@router.post("/{bot_id}/deploy-to-production", response_model=TrainStartedResponse, status_code=202)
async def deploy_to_production(
    request: Request,
    bot_id: uuid.UUID,
    token: Annotated[dict, Depends(require_roles("user"))],
):
    owner_id = uuid.UUID(token["user_id"])
    async with request.app.state.pool.acquire() as conn:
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
            result = await request.app.state.job_client.createJob(
                entity_id=str(bot_id),
                job_type="deploy",
                user_id=str(owner_id),
                amount=0.0,
                data={
                    "flow": "deploy",
                    "model_id": str(bot_id),
                    "model_type": bot["model_type"],
                    "is_test": False,
                    "version_id": build["version_id"],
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
    request: Request,
    bot_id: uuid.UUID,
    token: Annotated[dict, Depends(require_roles("user"))],
):
    owner_id = uuid.UUID(token["user_id"])
    async with request.app.state.pool.acquire() as conn:
        repo = BotRepository(conn)
        bot = await repo.get_bot(bot_id)
        if bot is None or bot["owner_id"] != owner_id:
            raise HTTPException(status_code=404, detail="bot_not_found")

        service = BotService(conn, request.app.state.job_client, request.app.state.storage)
        await service.delete_bot(bot_id)


# ── API key rotation ──────────────────────────────────────────────

@router.post("/{bot_id}/rotate-api-key")
async def rotate_api_key(
    request: Request,
    bot_id: uuid.UUID,
    token: Annotated[dict, Depends(require_roles("user"))],
):
    owner_id = uuid.UUID(token["user_id"])
    async with request.app.state.pool.acquire() as conn:
        repo = BotRepository(conn)
        bot = await repo.get_bot(bot_id)
        if bot is None or bot["owner_id"] != owner_id:
            raise HTTPException(status_code=404, detail="bot_not_found")

        service = BotService(conn, request.app.state.job_client, request.app.state.storage)
        plaintext_key = await service.rotate_api_key(bot_id)

    return {"api_key": plaintext_key}


# ── Инференс по API ключу (production) ───────────────────────────

@router.post("/inference")
async def inference_by_api_key(
    request: Request,
    body: InferRequest,
    x_api_key: Annotated[str | None, Header()] = None,
):
    if not x_api_key:
        raise HTTPException(status_code=401, detail="invalid_api_key")

    key_hash = hashlib.sha256(x_api_key.encode()).hexdigest()

    async with request.app.state.pool.acquire() as conn:
        repo = BotRepository(conn)
        bot = await repo.get_bot_by_key_hash(key_hash)
        if bot is None or bot["api_key_hash"] is None:
            raise HTTPException(status_code=401, detail="invalid_api_key")

        bot_id = bot["id"]
        user_id = bot["owner_id"]

        service = BotService(conn, request.app.state.job_client, request.app.state.storage)
        build = await service.get_production_build(bot_id)
        if build is None:
            raise HTTPException(status_code=400, detail="model_not_ready")

    try:
        async with httpx.AsyncClient(base_url=settings.model_router_url) as client:
            response = await client.post(
                "/infer",
                json={
                    "bot_id": str(bot_id),
                    "type_b": _MODEL_TYPE_TO_BOT_TYPE[bot["model_type"]],
                    "version_id": build["version_id"],
                    "is_test": False,
                    "text": body.text,
                },
                headers=_system_auth_headers(),
                timeout=5.0,
            )
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="model_router_unavailable")

    if response.status_code >= 500:
        raise HTTPException(status_code=502, detail="model_router_unavailable")

    response.raise_for_status()
    api_resp = response.json()
    answers_raw = api_resp.get("data", {}).get("list", [])
    answers = [
        AnswerItem(
            tag=a["tag"], name=a["name"], response=a["response"],
            weight=a["weight"], exact=a["exact"],
            is_probable_option=a.get("is_probable_option", False),
        )
        for a in answers_raw
    ]

    inference_id = uuid.uuid4()
    charge_payload = {
        "user_id": str(user_id),
        "operation_type": "inference",
        "operation_id": str(inference_id),
        "amount": 0.01,
    }
    billing_client: httpx.AsyncClient = request.app.state.billing_http
    charge_url = f"{billing_client.base_url}/charge"
    logger.info(
        "charge -> POST %s payload=%s auth_header=%s",
        charge_url,
        json.dumps(charge_payload),
        "set" if billing_client.headers.get("authorization") else "MISSING",
    )
    try:
        resp = await billing_client.post("/charge", json=charge_payload)
        logger.info(
            "charge <- status=%s body=%r headers=%s",
            resp.status_code,
            resp.text,
            dict(resp.headers),
        )
        if resp.status_code >= 400:
            logger.error(
                "charge FAILED status=%s body=%r payload=%s",
                resp.status_code,
                resp.text,
                json.dumps(charge_payload),
            )
    except Exception:
        logger.exception(
            "charge EXCEPTION url=%s payload=%s",
            charge_url,
            json.dumps(charge_payload),
        )

    return InferResponse(answers=answers)


# ── Инференс через JWT (playground/test) ─────────────────────────

@router.post("/{bot_id}/inference")
async def inference_test(
    request: Request,
    bot_id: uuid.UUID,
    body: InferRequest,
    token: Annotated[dict, Depends(require_roles("user"))],
):
    user_id = uuid.UUID(token["user_id"])

    async with request.app.state.pool.acquire() as conn:
        repo = BotRepository(conn)
        bot = await repo.get_bot(bot_id)
        if bot is None or bot["owner_id"] != user_id:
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
                    "type_b": _MODEL_TYPE_TO_BOT_TYPE[bot["model_type"]],
                    "version_id": build["version_id"],
                    "is_test": True,
                    "text": body.text,
                },
                headers=_system_auth_headers(),
                timeout=30,
            )
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="model_router_unavailable")

    if response.status_code == 503:
        detail = response.json().get("detail")
        if detail == "test_model_not_deployed":
            settings_val = build["settings"] or {}
            if isinstance(settings_val, str):
                settings_val = json.loads(settings_val)
            owner_id_str = str(user_id)
            try:
                result = await request.app.state.job_client.createJob(
                    entity_id=str(bot_id),
                    job_type="deploy",
                    user_id=owner_id_str,
                    amount=0.0,
                    data={
                        "flow": "deploy",
                        "model_id": str(bot_id),
                        "model_type": bot["model_type"],
                        "is_test": True,
                        "version_id": build["version_id"],
                        "dataset_path": build["dataset_path"],
                        "settings": settings_val,
                        "owner_id": owner_id_str,
                    },
                )
                return JSONResponse(
                    status_code=202,
                    content={"status": "loading", "job_id": result["job_id"]},
                )
            except Exception:
                return JSONResponse(status_code=202, content={"status": "loading"})

    if response.status_code >= 500:
        raise HTTPException(status_code=502, detail="model_router_unavailable")

    response.raise_for_status()
    api_resp = response.json()
    answers_raw = api_resp.get("data", {}).get("list", [])
    return InferResponse(answers=answers_raw)


@router.get("/internal/production-models", include_in_schema=False)
async def get_all_production_models(
    request: Request,
    credentials: HTTPAuthorizationCredentials = Depends(HTTPBearer()),
):
    """Internal endpoint for model_deployer: returns all bots with a trained production build."""
    if credentials.credentials != settings.system_token:
        raise HTTPException(status_code=403, detail="forbidden")

    async with request.app.state.pool.acquire() as conn:
        service = BotService(conn, request.app.state.job_client, request.app.state.storage)
        return await service.get_all_production_models()
