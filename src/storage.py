import boto3
from botocore.exceptions import ClientError
from src.config import settings

# boto3 синхронный — используем в run_in_executor если нужна async
# Для загрузки файлов это приемлемо — операция разовая и не блокирует долго
_s3 = boto3.client(
    "s3",
    endpoint_url=settings.ycs_endpoint,
    aws_access_key_id=settings.ycs_key_id,
    aws_secret_access_key=settings.ycs_key_secret,
)


def upload_dataset(file_bytes: bytes, path: str) -> str:
    """
    Загружает датасет в YCS в универсальном JSON-формате.
    path — ключ объекта в бакете.
    Возвращает путь (он же и есть dataset_path который хранится в bot_builds).
    """
    _s3.put_object(
        Bucket=settings.ycs_bucket,
        Key=path,
        Body=file_bytes,
        ContentType="application/json",
    )
    return path


def download_dataset(path: str) -> bytes:
    """Скачивает датасет из YCS и возвращает байты."""
    response = _s3.get_object(Bucket=settings.ycs_bucket, Key=path)
    return response["Body"].read()


def delete_object(path: str):
    try:
        _s3.delete_object(Bucket=settings.ycs_bucket, Key=path)
    except ClientError:
        pass


def object_exists(path: str) -> bool:
    try:
        _s3.head_object(Bucket=settings.ycs_bucket, Key=path)
        return True
    except ClientError:
        return False