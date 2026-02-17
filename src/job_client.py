import httpx
from src.config import settings

_client: httpx.AsyncClient | None = None


async def create_client():
    global _client
    _client = httpx.AsyncClient(
        base_url=settings.job_service_url,
        headers={"Authorization": f"Bearer {settings.system_token}"},
        timeout=10.0,
    )


async def close_client():
    global _client
    if _client:
        await _client.aclose()


def get_client() -> httpx.AsyncClient:
    return _client


async def get_job(job_id: str) -> dict:
    response = await get_client().get(f"/jobs/{job_id}")
    response.raise_for_status()
    return response.json()


async def create_job(
    entity_id: str,
    job_type: str,
    user_id: str,
    amount: float,
    data: dict,
    is_chain: bool = False,
) -> dict:
    response = await get_client().post(
        "/",
        json={
            "entity_id": entity_id,
            "job_type": job_type,
            "user_id": user_id,
            "amount": amount,
            "data": data,
            "is_chain": is_chain,
        },
    )
    response.raise_for_status()
    return response.json()