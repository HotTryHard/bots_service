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
| `BOTS_DATABASE_URL` | PostgreSQL DSN | `postgresql://user:pass@postgres/db` |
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
| `POST` | `/bots` | Создать бота (multipart/form-data) |
| `GET` | `/bots` | Список ботов текущего пользователя |
| `GET` | `/bots/{bot_id}` | Получить бота с билдами |
| `PUT` | `/bots/{bot_id}` | Обновить бота, датасет и/или настройки обучения |
| `DELETE` | `/bots/{bot_id}` | Удалить бота |

**`POST /bots` — поля формы:**

| Поле | Тип | Описание |
|---|---|---|
| `name` | string | Название бота |
| `model_type` | string | `fasttext` или `bert` |
| `test_dataset` | file | Датасет для тест-билда (опционально) |

**`PUT /bots/{bot_id}` — поля формы:**

| Поле | Тип | Описание |
|---|---|---|
| `name` | string | Название бота |
| `model_type` | string | Тип модели |
| `test_dataset` | file | Новый датасет для тест-билда (опционально) |
| `test_settings` | string | JSON-строка с параметрами обучения (опционально) |

Пример `test_settings`:
```json
{"wordNGrams": 3}
```

### Обучение

| Метод | Путь | Описание |
|---|---|---|
| `POST` | `/bots/{bot_id}/train` | Запустить обучение тест-билда |

```http
POST /bots/{bot_id}/train
Content-Type: application/json

{"target": "test"}
```

> **Production-билд иммутабелен**: запрос с `target: "production"` вернёт `403 production_build_is_immutable`.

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
- Находит билд по `version_id = job_id` из сообщения
- Если `reason == "success"` — обновляет `bot_builds.status = 'ready'`
- Если `reason != "success"` — обновляет `bot_builds.status = 'failed'`
- Если `target == "test"` и успех — публикует `queue.deployModel`

### Публикует

| Очередь | Описание |
|---|---|
| `queue.deployModel` | Запрос на деплой тестовой модели после обучения |

**`queue.deployModel` payload:**
```json
{
  "model_id": "<bot_id>",
  "model_type": "fasttext",
  "is_test": true,
  "version_id": "<job_id>",
  "settings": {"wordNGrams": 3}
}
```

## Схема базы данных

```sql
-- Схема: bots

bots
  id         UUID PRIMARY KEY
  owner_id   UUID
  name       VARCHAR
  model_type VARCHAR   -- fasttext | bert
  api_key    UUID      -- для инференса production модели

bot_builds
  id           UUID PRIMARY KEY
  bot_id       UUID REFERENCES bots(id) ON DELETE CASCADE
  target       VARCHAR   -- production | test
  dataset_path VARCHAR   -- путь к датасету в YCS
  version_id   UUID      -- = job_id последнего обучения; по нему находим model_{version_id}.bin в YCS
  settings     JSONB     -- параметры обучения: {"wordNGrams": 3}
  status       VARCHAR   -- untrained | training | ready | failed
  UNIQUE (bot_id, target)
```

Миграции применяются автоматически при старте (файлы в `migrations/` в алфавитном порядке).

## Концепция билдов

Каждый бот имеет ровно **два** билда, создаваемых при создании бота:

- **production** — доступен для инференса через `api_key` из внешних систем. **Иммутабелен**: нельзя менять датасет, настройки, нельзя запускать обучение.
- **test** — используется в playground, может выгружаться из памяти при простое. Обновляется через `PUT /bots/{id}`, обучается через `POST /bots/{id}/train`.

Статусы билда: `untrained → training → ready | failed`

Поле `version_id` в `bot_builds` хранит `job_id` последнего запуска обучения. Файл модели в YCS: `model_{version_id}.bin`.

## Структура файлов

```
bots_service/
├── index.py                      # FastAPI app + lifespan (включает RabbitMQ consumer)
├── migrations/
│   ├── 0001_initial.sql          # DDL схемы bots
│   ├── 0002_rename_user_id_to_owner_id.sql
│   └── 0003_rename_job_id_settings.sql  # job_id→version_id, добавить settings JSONB
└── src/
    ├── config.py                 # Settings
    ├── database.py               # asyncpg pool (с JSONB-кодеком)
    ├── migrate.py                # run_migrations()
    ├── storage.py                # YCS: upload/download датасетов
    ├── job_client.py             # HTTP-клиент к JobService
    ├── rabbitmq.py               # RabbitMQ: publish_deploy_model()
    ├── controllers/bots.py       # APIRouter /bots/*
    ├── dtos/bots.py              # Pydantic модели
    ├── repositories/bots.py      # SQL-запросы
    ├── services/bots.py          # бизнес-логика
    └── workers/
        └── consumer.py           # Consumer queue.jobComplete
```

## Флоу обучения

1. `POST /bots/{id}/train` — BotService читает `settings` из тест-билда, создаёт джобу в JobService с полем `settings` в `data`.
2. JobService возвращает `job_id`, BotService сохраняет его в `bot_builds.version_id` и ставит статус `training`.
3. JobService управляет заморозкой средств и публикует задачу воркеру.
4. После завершения BotService получает `queue.jobComplete`, обновляет `bot_builds.status` и инициирует деплой тестовой модели.

## Флоу инференса

**Production:** `POST /bots/{id}/inference` → проверяет `api_key` → проверяет статус `ready` → вызывает `ModelRouter POST /infer {version_id}` → возвращает результат.

**Test (playground):** `POST /bots/{id}/playground/infer` → вызывает `ModelRouter POST /infer {is_test: true, version_id}` → если 503 (модель не загружена) — возвращает ошибку клиенту.
