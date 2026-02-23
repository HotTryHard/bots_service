from pydantic_settings import BaseSettings

class Settings(BaseSettings):
    bots_database_url: str
    rabbitmq_url: str
    job_service_url: str
    billing_service_url: str
    model_router_url: str
    ycs_bucket: str
    ycs_key_id: str
    ycs_key_secret: str
    ycs_endpoint: str = "https://storage.yandexcloud.net"
    redis_url: str
    jwt_secret: str
    system_token: str

    class Config:
        env_file = ".env"
        extra = "ignore"

settings = Settings()