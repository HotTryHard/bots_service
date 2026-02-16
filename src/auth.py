import uuid
import jwt
from fastapi import HTTPException, Request, Depends
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials

from src.config import settings

http_bearer = HTTPBearer()


def require_roles(*roles: str):
    async def dependency(
        request: Request,
        credentials: HTTPAuthorizationCredentials = Depends(http_bearer),
    ) -> dict:
        try:
            payload = jwt.decode(credentials.credentials, settings.jwt_secret, algorithms=["HS256"])
        except jwt.PyJWTError:
            raise HTTPException(status_code=401, detail="unauthorized")
        if payload.get("role") not in roles:
            raise HTTPException(status_code=403, detail="forbidden")
        request.state.user_id = uuid.UUID(payload["user_id"])
        request.state.role = payload["role"]
        return payload

    return dependency
