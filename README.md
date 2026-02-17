# BotService

Центральный сервис управления ботами. Принимает все пользовательские запросы связанные с ботами: создание, редактирование, инференс через API и playground.

## Технологии

- **Python 3.11** / **FastAPI** / **uvicorn** — порт `8002`
- **PostgreSQL 16** (схема `bots`) — asyncpg без ORM
- **RabbitMQ** — aio-pika (слушает `queue.jobComplete`)
- **Redis** — Pub/Sub для публикации `set_next` после создания deploy-джобы
- **Yandex Cloud Storage** — хранение датасетов (boto3)
- **JobService** — HTTP-клиент для создания и опроса задач обучения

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
| `REDIS_URL` | Redis URL | `redis://redis:6379/0` |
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
| `POST` | `/bots` | Создать бота и запустить обучение (multipart/form-data) |
| `GET` | `/bots` | Список ботов текущего пользователя |
| `GET` | `/bots/{bot_id}` | Получить бота с билдами |
| `PUT` | `/bots/{bot_id}` | Обновить имя бота и запустить обучение с новым датасетом |
| `DELETE` | `/bots/{bot_id}` | Удалить бота |
| `POST` | `/bots/{bot_id}/deploy-to-production` | Продвинуть обученную test-модель в production |
| `POST` | `/bots/{bot_id}/rotate-api-key` | Сгенерировать новый API ключ (возвращает plaintext один раз) |

**`POST /bots` — поля формы:**

| Поле | Тип | Обязателен | Описание |
|---|---|---|---|
| `name` | string | да | Название бота |
| `model_type` | string | да | `fasttext` или `bert` |
| `test_dataset` | file | **да** | Датасет для обучения |
| `test_settings` | string | нет | JSON-строка с параметрами обучения (валидируется под `model_type`) |

Ответ `202`:
```json
{"job_id": "<uuid>", "bot_id": "<uuid>"}
```

> Бот **не создаётся в БД сразу** — он появляется только после успешного завершения обучения (`queue.jobComplete` с `reason="success"`). Пока идёт обучение, `GET /bots/{bot_id}` возвращает `404`.

**`PUT /bots/{bot_id}` — поля формы:**

| Поле | Тип | Обязателен | Описание |
|---|---|---|---|
| `name` | string | да | Название бота |
| `test_dataset` | file | **да** | Новый датасет для обучения |
| `test_settings` | string | нет | JSON-строка с параметрами обучения |

Ответ `202`:
```json
{"job_id": "<uuid>"}
```

> `model_type` не принимается — тип модели иммутабелен после создания.
> Имя бота обновляется в БД немедленно. Данные билда обновляются только при успешном завершении обучения.

Пример `test_settings`:
```json
{"wordNGrams": 3}
```

### Инференс (production)

| Метод | Путь | Описание |
|---|---|---|
| `POST` | `/bots/{bot_id}/inference` | Классификация по `X-Api-Key` |

```http
POST /bots/{bot_id}/inference
X-Api-Key: <plaintext_key>
Content-Type: application/json

{"text": "как оформить возврат"}
```

API ключ хранится в БД как SHA-256 хэш. Plaintext ключ возвращается **только один раз** при вызове `POST /bots/{bot_id}/rotate-api-key`. В ответе `GET /bots` присутствует `has_api_key: bool` и `api_key_hint` (первые 8 символов).

### API ключ

| Метод | Путь | Описание |
|---|---|---|
| `POST` | `/bots/{bot_id}/rotate-api-key` | Сгенерировать новый API ключ |

Ответ:
```json
{"api_key": "a1b2c3d4e5f6..."}
```

При создании бота (`POST /bots`) ключ **не генерируется** — `has_api_key: false`. Первый ключ нужно выпустить явно через этот эндпоинт. Каждый вызов аннулирует предыдущий ключ.

### Playground (тестовая модель)

| Метод | Путь | Описание |
|---|---|---|
| `GET` | `/bots/{bot_id}/test-instance/status` | Статус тестового инстанса; триггерит deploy-джобу если не загружена |
| `POST` | `/bots/{bot_id}/playground/stop` | Остановить тестовый инстанс |
| `POST` | `/bots/{bot_id}/playground/infer` | Инференс на тестовой модели |

`GET /bots/{bot_id}/test-instance/status` — основной эндпоинт для открытия playground:
- Если тест-билд не обучен (`version_id IS NULL`) → `400 test_model_not_ready`
- Если модель загружена → `{"status": "ready"}`
- Если не загружена → создаёт deploy-джобу → `{"status": "loading", "job_id": "..."}`
- Если deploy-джоба уже идёт (409) → `{"status": "loading"}` (без `job_id`)

> Если билд ещё не обучен (`version_id` не задан), возвращает `400 test_model_not_ready`.

| `GET` | `/health` | Health check |

## RabbitMQ

### Слушает

| Очередь | Описание |
|---|---|
| `queue.jobComplete` | Результат завершённого обучения |

При получении `jobComplete`:
- Запрашивает данные джобы из JobService (`GET /jobs/{job_id}`)
- Если `reason == "success"` и `flow == "create"` — создаёт бота с обоими билдами в одной транзакции
- Если `reason == "success"` и `flow == "update"` — обновляет тест-билд, удаляет старый датасет из YCS
- При успехе создаёт deploy-джобу (`job_type="deploy"`, `is_test=true`) через JobService — тест-модель деплоится по стандартному job-флоу; после создания публикует `{"type": "set_next", "next_job_id": "<deploy_job_id>"}` в Redis канал `job:{train_job_id}`, чтобы SSE-клиент мог переключиться на новый поток
- Если `reason == "success"` и `flow == "deploy"` и `is_test=false` — обновляет production билд в БД
- Если `reason != "success"` и `flow in ("create", "update")` — удаляет новый датасет из YCS (билд не изменился)

## Схема базы данных

```sql
-- Схема: bots

bots
  id            UUID PRIMARY KEY
  owner_id      UUID
  name          VARCHAR
  model_type    VARCHAR       -- fasttext | bert
  api_key_hash  VARCHAR(64)   -- SHA-256 хэш API ключа; NULL пока ключ не выпущен
  api_key_hint  VARCHAR(8)    -- первые 8 символов plaintext ключа для отображения

bot_builds
  id           UUID PRIMARY KEY
  bot_id       UUID REFERENCES bots(id) ON DELETE CASCADE
  target       VARCHAR   -- production | test
  dataset_path VARCHAR   -- путь к датасету в YCS
  version_id   UUID      -- = job_id успешного обучения; по нему находим model_{version_id}.bin
  settings     JSONB     -- параметры обучения: {"wordNGrams": 3}
  UNIQUE (bot_id, target)
```

> Билд существует = он успешно обучен. Нет поля `status` — для проверки готовности смотреть на `version_id IS NOT NULL`. Идёт ли обучение — смотреть в JobService.

Миграции применяются автоматически при старте (файлы в `migrations/` в алфавитном порядке).

## Концепция билдов

Каждый бот имеет ровно **два** билда, создаваемых при **первом успешном обучении**:

- **production** — доступен для инференса через `api_key` из внешних систем. Обновляется через `POST /bots/{id}/deploy-to-production`.
- **test** — используется в playground. Обновляется через `PUT /bots/{id}`.

Поле `version_id` в `bot_builds` хранит `job_id` последнего успешного обучения. Файл модели в YCS: `model_{version_id}.bin`.

## Флоу создания бота

```
POST /bots (name, model_type, test_dataset REQUIRED)
    ├── generate bot_id, upload_id
    ├── upload → datasets/{bot_id}/{upload_id}
    ├── create_job(data={flow:"create", bot_id, owner_id, name, model_type,
    │                    dataset_path, settings:{}, target:"test"})
    └── return 202 {job_id, bot_id}   ← бот ещё НЕ в БД

queue.jobComplete (reason=success, flow=create)
    ├── insert bots + insert bot_builds(production) + insert bot_builds(test) — одна транзакция
    ├── create_job(job_type="deploy", is_test=true, version_id=job_id)
    └── redis.publish("job:{train_job_id}", {type:"set_next", next_job_id:deploy_job_id})

queue.jobComplete (reason=failed/cancel)
    └── delete dataset_path from YCS   ← бот так и не появится в БД
```

## Флоу обновления бота

```
PUT /bots/{id} (name, test_dataset REQUIRED, test_settings?)
    ├── update bots.name immediately
    ├── upload → datasets/{bot_id}/{upload_id}
    ├── create_job(data={flow:"update", bot_id, model_type,
    │                    dataset_path, settings, old_dataset_path, target:"test"})
    └── return 202 {job_id}

queue.jobComplete (reason=success, flow=update)
    ├── delete old_dataset_path from YCS
    ├── update bot_builds(test): dataset_path, version_id, settings
    ├── create_job(job_type="deploy", is_test=true, version_id=job_id)
    └── redis.publish("job:{train_job_id}", {type:"set_next", next_job_id:deploy_job_id})

queue.jobComplete (reason=failed/cancel)
    └── delete new dataset_path from YCS   ← билд не изменился
```

## Флоу deploy-to-production

```
POST /bots/{id}/deploy-to-production
    ├── get bot_builds(test) — проверяем version_id IS NOT NULL
    ├── create_job(job_type="deploy", amount=0, is_test=false,
    │            version_id=build["version_id"])
    └── return 202 {job_id}

queue.jobComplete (reason=success, flow=deploy, is_test=false)
    └── update bot_builds(production): version_id, dataset_path, settings

queue.jobComplete (reason=failed/cancel, flow=deploy)
    └── production билд не изменился
```

## Флоу инференса

**Production:** `POST /bots/{id}/inference` → ищет бота по `bot_id`, вычисляет `sha256(X-Api-Key)`, сравнивает с `api_key_hash` в БД → проверяет `version_id IS NOT NULL` → вызывает `ModelRouter POST /infer {version_id}` → возвращает результат.

**Test (playground):** `POST /bots/{id}/playground/infer` → проверяет `version_id IS NOT NULL` → вызывает `ModelRouter POST /infer-test {is_test: true, version_id}`.

## Структура файлов

```
bots_service/
├── index.py                      # FastAPI app + lifespan (включает RabbitMQ consumer)
├── migrations/
│   ├── 0001_initial.sql          # DDL схемы bots
│   ├── 0002_rename_user_id_to_owner_id.sql
│   ├── 0003_rename_job_id_settings.sql  # job_id→version_id, добавить settings JSONB
│   ├── 0004_drop_build_status.sql       # DROP COLUMN status
│   └── 0005_hashed_api_key.sql          # DROP api_key, ADD api_key_hash + api_key_hint
└── src/
    ├── config.py                 # Settings
    ├── database.py               # asyncpg pool (с JSONB-кодеком)
    ├── migrate.py                # run_migrations()
    ├── storage.py                # YCS: upload/delete датасетов
    ├── job_client.py             # HTTP-клиент к JobService
    ├── rabbitmq.py               # RabbitMQ: init_rabbitmq()
    ├── redis.py                  # Redis: init/close/get_redis()
    ├── controllers/bots.py       # APIRouter /bots/*
    ├── dtos/bots.py              # Pydantic модели (BotResponse, TestInstanceStatusResponse, …)
    ├── dtos/settings.py          # FasttextSettings, BertSettings, parse_settings()
    ├── repositories/bots.py      # SQL-запросы
    ├── services/bots.py          # бизнес-логика
    └── workers/
        └── consumer.py           # Consumer queue.jobComplete
```
