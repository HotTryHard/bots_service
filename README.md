# BotService

Центральный сервис управления ботами. Принимает все пользовательские запросы связанные с ботами: создание, редактирование, запуск обучения, инференс через API и playground.

## Технологии

- **Python 3.11** / **FastAPI** / **uvicorn** — порт `8002`
- **PostgreSQL 16** (схема `bots`) — asyncpg без ORM
- **RabbitMQ** — aio-pika (слушает `queue.jobComplete`, публикует `queue.deployModel`)
- **Yandex Cloud Storage** — хранение датасетов (boto3)
- **JobService** — HTTP-клиент для создания задач обучения

## Запуск

```bash
pip install -r requirements.txt
uvicorn index:app --host 0.0.0.0 --port 8002
```

## Переменные окружения

| Переменная | Описание | Пример |
|---|---|---|
| `DATABASE_URL` | PostgreSQL DSN | `postgresql://user:pass@postgres/db` |
| `RABBITMQ_URL` | AMQP URL | `amqp://user:pass@rabbitmq/` |
| `JOB_SERVICE_URL` | URL JobService | `http://job_service:8003` |
| `MODEL_ROUTER_URL` | URL ModelRouter | `http://model_router:8006` |
| `YCS_BUCKET` | Имя бакета в YCS | `my-bucket` |
| `YCS_KEY_ID` | Access key ID | — |
| `YCS_KEY_SECRET` | Secret access key | — |

## REST API

Все защищённые эндпоинты требуют JWT-токен в заголовке `Authorization: Bearer <token>`.

### Управление ботами

| Метод | Путь | Описание |
|---|---|---|
| `POST` | `/bots` | Создать бота (multipart/form-data с датасетами) |
| `GET` | `/bots` | Список ботов текущего пользователя |
| `GET` | `/bots/{bot_id}` | Получить бота |
| `PUT` | `/bots/{bot_id}` | Обновить бота и/или датасет |
| `DELETE` | `/bots/{bot_id}` | Удалить бота |

### Обучение

| Метод | Путь | Описание |
|---|---|---|
| `POST` | `/bots/{bot_id}/train` | Запустить обучение |

```http
POST /bots/{bot_id}/train
Content-Type: application/json

{"target": "production"}   -- или "test"
```

### Инференс (production)

| Метод | Путь | Описание |
|---|---|---|
| `POST` | `/bots/{bot_id}/inference` | Классификация по `X-Api-Key` |

```http
POST /bots/{bot_id}/inference
X-Api-Key: <api_key>
Content-Type: application/json

{"text": "как оформить возврат"}
```

### Playground (тестовая модель)

| Метод | Путь | Описание |
|---|---|---|
| `POST` | `/bots/{bot_id}/playground/start` | Поднять тестовый инстанс модели |
| `POST` | `/bots/{bot_id}/playground/stop` | Остановить тестовый инстанс |
| `POST` | `/bots/{bot_id}/playground/infer` | Инференс на тестовой модели |

| `GET` | `/health` | Health check |

## RabbitMQ

### Слушает

| Очередь | Описание |
|---|---|
| `queue.jobComplete` | Результат завершённого обучения |

При получении `jobComplete`:
- Если `reason == "success"` — обновляет статус билда на `ready`
- Если `target == "test"` и успех — публикует `queue.deployModel` для автоматического деплоя тестовой модели

### Публикует

| Очередь | Описание |
|---|---|
| `queue.deployModel` | Запрос на деплой тестовой модели после обучения |

**`queue.deployModel` payload:**
```json
{
  "model_id": "<bot_id>",
  "model_type": "fasttext",
  "is_test": true
}
```

## Схема базы данных

```sql
-- Схема: bots

bots
  id         UUID PRIMARY KEY
  user_id    UUID
  name       VARCHAR
  model_type VARCHAR   -- fasttext | bert
  api_key    UUID      -- для инференса production модели

bot_builds
  id           UUID PRIMARY KEY
  bot_id       UUID REFERENCES bots(id) ON DELETE CASCADE
  target       VARCHAR   -- production | test
  dataset_path VARCHAR   -- путь к датасету в YCS
  job_id       UUID      -- job_id последнего обучения
  status       VARCHAR   -- untrained | training | ready | failed
  UNIQUE (bot_id, target)
```

Миграции применяются автоматически при старте (`migrations/0001_initial.sql`).

## Концепция билдов

Каждый бот имеет ровно **два** билда, создаваемых при создании бота:

- **production** — доступен для инференса через `api_key` из внешних систем
- **test** — используется в playground, может выгружаться из памяти при простое

Статусы билда: `untrained → training → ready | failed`

## Структура файлов

```
bots_service/
├── index.py                      # FastAPI app + lifespan
├── migrations/
│   └── 0001_initial.sql          # DDL схемы bots
└── src/
    ├── config.py                 # Settings
    ├── database.py               # asyncpg pool
    ├── migrate.py                # run_migrations()
    ├── storage.py                # YCS: upload/download датасетов
    ├── job_client.py             # HTTP-клиент к JobService
    ├── controllers/bots.py       # APIRouter /bots/*
    ├── dtos/bots.py              # Pydantic модели
    ├── repositories/bots.py      # SQL-запросы
    └── services/bots.py          # бизнес-логика
```

## Флоу обучения

1. `POST /bots/{id}/train` — BotService создаёт джобу в JobService (HTTP POST `/jobs`).
2. JobService возвращает `job_id`, BotService сохраняет его в `bot_builds.job_id` и ставит статус `training`.
3. JobService управляет заморозкой средств и публикует задачу воркеру.
4. После завершения BotService получает `queue.jobComplete` и обновляет `bot_builds.status`.

## Флоу инференса

**Production:** `POST /bots/{id}/inference` → проверяет `api_key` → проверяет статус `ready` → вызывает `ModelRouter POST /infer` → возвращает результат.

**Test (playground):** `POST /bots/{id}/playground/infer` → вызывает `ModelRouter POST /infer {is_test: true}` → если 503 (модель не загружена) — возвращает ошибку клиенту.
