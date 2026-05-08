# BotService

Главный сервис платформы. Через него пользователь делает всё связанное с ботами: создаёт их, загружает датасеты, запускает обучение и отправляет сообщения на классификацию.

Под капотом BotService координирует несколько других сервисов: просит JobService создать задачу обучения, ждёт результата через RabbitMQ, и после успеха сохраняет бота в БД. Для инференса обращается напрямую к UniversalRunner.

**Порт:** `8002` | **База данных:** схема `bots` в PostgreSQL

---

## API

Все эндпоинты (кроме inference через API-ключ) требуют `Authorization: Bearer <JWT>`.

### Управление ботами

| Метод | Путь | Что делает |
|---|---|---|
| `POST` | `/bots` | Создать бота и запустить обучение |
| `GET` | `/bots` | Список ботов текущего пользователя |
| `GET` | `/bots/{bot_id}` | Получить бота с информацией о билдах |
| `PUT` | `/bots/{bot_id}` | Переобучить с новым датасетом |
| `DELETE` | `/bots/{bot_id}` | Удалить бота |
| `POST` | `/bots/{bot_id}/deploy-to-production` | Продвинуть test-модель в production |
| `POST` | `/bots/{bot_id}/rotate-api-key` | Сгенерировать API-ключ (plaintext — только один раз) |
| `POST` | `/bots/{bot_id}/inference` | Классифицировать сообщение |
| `GET` | `/health` | Health check |

### Создать бота

```http
POST /bots
Authorization: Bearer <token>
Content-Type: multipart/form-data

name=Support Bot
model_type=fasttext
test_dataset=<file>
test_settings={"wordNGrams":3}
```
```json
{"job_id": "a1b2c3d4-...", "bot_id": "b2c3d4e5-..."}
```

> Бот появится в БД только после успешного завершения обучения. До этого `GET /bots/{bot_id}` возвращает 404.

### Список ботов

```http
GET /bots
Authorization: Bearer <token>
```
```json
[
  {
    "id": "b2c3d4e5-...",
    "name": "Support Bot",
    "model_type": "fasttext",
    "has_api_key": true,
    "api_key_hint": "sk-a1b2c3",
    "builds": {
      "test":       {"version_id": 3, "settings": {"wordNGrams": 3}},
      "production": {"version_id": 2, "settings": {"wordNGrams": 2}}
    }
  }
]
```

### Получить бота

```http
GET /bots/{bot_id}
Authorization: Bearer <token>
```
```json
{
  "id": "b2c3d4e5-...",
  "name": "Support Bot",
  "model_type": "fasttext",
  "has_api_key": true,
  "api_key_hint": "sk-a1b2c3",
  "builds": {
    "test":       {"version_id": 3, "dataset_path": "datasets/.../...", "settings": {"wordNGrams": 3}},
    "production": {"version_id": 2, "dataset_path": "datasets/.../...", "settings": {"wordNGrams": 2}}
  }
}
```

### Переобучить бота

```http
PUT /bots/{bot_id}
Authorization: Bearer <token>
Content-Type: multipart/form-data

name=Support Bot v2
test_dataset=<file>
```
```json
{"job_id": "c3d4e5f6-..."}
```

### Inference (production)

```http
POST /bots/{bot_id}/inference
X-Api-Key: sk-a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4
Content-Type: application/json

{"text": "как оформить возврат"}
```
```json
{"intent": "refund", "confidence": 0.92}
```

### Inference (playground / test-модель)

```http
POST /bots/{bot_id}/inference
Authorization: Bearer <token>
Content-Type: application/json

{"text": "как оформить возврат", "is_test": true}
```
```json
{"intent": "refund", "confidence": 0.87}
```

Если модель ещё не загружена в раннер — `202`:
```json
{"status": "loading", "job_id": "d4e5f6a7-..."}
```

### Деплой в production

```http
POST /bots/{bot_id}/deploy-to-production
Authorization: Bearer <token>
```
```json
{"job_id": "e5f6a7b8-..."}
```

### API-ключ

```http
POST /bots/{bot_id}/rotate-api-key
Authorization: Bearer <token>
```
```json
{"api_key": "sk-a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4"}
```

Ключ возвращается plaintext только один раз. В `GET /bots` будет виден только `api_key_hint` — первые 8 символов.

---

## Переменные окружения

| Переменная | Пример |
|---|---|
| `DATABASE_URL` | `postgresql://user:pass@postgres/db` |
| `RABBITMQ_URL` | `amqp://user:pass@rabbitmq/` |
| `REDIS_URL` | `redis://redis:6379/0` |
| `JOB_SERVICE_URL` | `http://job_service:8003` |
| `BILLING_SERVICE_URL` | `http://billing_and_payment:8001` |
| `RUNNER_URL` | `http://universal_runner:8000` |
| `YCS_BUCKET` | `my-bucket` |
| `YCS_KEY_ID` | — |
| `YCS_KEY_SECRET` | — |

---

## Жизненный цикл бота

### Создание

```
POST /bots
  └── Загрузить датасет в YCS (datasets/{bot_id}/{upload_id})
  └── Создать джобу в JobService → вернуть 202 {job_id, bot_id}

queue.jobComplete (reason=success, flow=create)
  └── INSERT bots + INSERT bot_builds(test) + INSERT bot_builds(production)
  └── Создать deploy-джобу (is_test=true) → Redis: set_next → SSE-клиент переключается

queue.jobComplete (reason=failed, flow=create)
  └── Удалить датасет из YCS. Бот не создаётся.
```

### Переобучение

```
PUT /bots/{id}
  └── Обновить name немедленно
  └── Загрузить новый датасет в YCS
  └── Создать джобу → вернуть 202 {job_id}

queue.jobComplete (reason=success, flow=update)
  └── Удалить старый датасет из YCS
  └── Обновить bot_builds(test): dataset_path, version_id, settings
  └── Создать deploy-джобу (is_test=true)

queue.jobComplete (reason=failed, flow=update)
  └── Удалить новый датасет из YCS. Билд не изменился.
```

### Деплой в production

```
POST /bots/{id}/deploy-to-production
  └── Проверить что у test-билда есть version_id
  └── Создать deploy-джобу (is_test=false, amount=0)

queue.jobComplete (reason=success, flow=deploy, is_test=false)
  └── Обновить bot_builds(production): version_id, dataset_path, settings
```

---

## RabbitMQ

**Слушает:** `queue.jobComplete` — результат завершённого обучения или деплоя.

---

## Схема базы данных

```sql
-- Схема: bots

bots
  id            UUID PRIMARY KEY
  owner_id      UUID
  name          VARCHAR
  model_type    VARCHAR       -- fasttext
  api_key_hash  VARCHAR(64)   -- SHA-256 хэш; NULL пока ключ не выпущен
  api_key_hint  VARCHAR(8)    -- первые 8 символов для отображения

bot_builds
  id           UUID PRIMARY KEY
  bot_id       UUID REFERENCES bots(id) ON DELETE CASCADE
  target       VARCHAR       -- production | test
  dataset_path VARCHAR       -- путь к датасету в YCS
  version_id   INTEGER       -- = version_id успешного обучения
  settings     JSONB         -- {"wordNGrams": 3}
  UNIQUE (bot_id, target)
```

Билд существует = обучение прошло успешно. `version_id IS NOT NULL` = модель готова к деплою.

Файл модели в YCS: `model_{AbstractBot.getModelId(bot_id, version_id, bot_type)}.bin`

Миграции применяются автоматически при старте (`migrations/` в алфавитном порядке).

---

## Структура файлов

```
bots_service/
├── index.py                     # FastAPI app + lifespan
├── migrations/
└── src/
    ├── config.py
    ├── controllers/bots.py      # APIRouter /bots/*
    ├── dtos/                    # Pydantic схемы запросов/ответов
    ├── repositories/bots.py     # SQL-запросы
    ├── services/bots.py         # Бизнес-логика
    └── workers/consumer.py      # Consumer queue.jobComplete
```
