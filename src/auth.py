import uuid
import jwt
from typing import Annotated
from fastapi import Header, HTTPException, Request

from src.config import settings


def require_roles(*roles: str):
    async def dependency(
        request: Request,
        authorization: Annotated[str, Header()],
    ) -> dict:
        if not authorization.startswith("Bearer "):
            raise HTTPException(status_code=401, detail="unauthorized")
        token = authorization[7:]
        try:
            payload = jwt.decode(token, settings.jwt_secret, algorithms=["HS256"])
        except jwt.PyJWTError:
            raise HTTPException(status_code=401, detail="unauthorized")
        if payload.get("role") not in roles:
            raise HTTPException(status_code=403, detail="forbidden")
        request.state.user_id = uuid.UUID(payload["sub"])
        request.state.role = payload["role"]
        return payload

    return dependency
