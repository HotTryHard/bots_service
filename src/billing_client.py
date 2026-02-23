import httpx
from src.config import settings

_client: httpx.AsyncClient | None = None


async def create_client():
    global _client
    _client = httpx.AsyncClient(
        base_url=settings.billing_service_url,
        headers={"Authorization": f"Bearer {settings.system_token}"},
        timeout=5.0,
    )


async def close_client():
    global _client
    if _client:
        await _client.aclose()


async def charge(
    user_id: str,
    operation_type: str,
    operation_id: str,
    amount: float,
) -> None:
    response = await _client.post(
        "/charge",
        json={
            "user_id": user_id,
            "operation_type": operation_type,
            "operation_id": operation_id,
            "amount": str(amount),
        },
    )
    response.raise_for_status()
