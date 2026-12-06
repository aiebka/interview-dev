<img src="assets/icon.svg" width="64" height="64" alt="">

# interview_dev

Стартовый веб-чат с AI-ассистентом для технического интервью. С PostgreSQL приложение поддерживает регистрацию, вход и сохранение личных чатов. При пустом `DATABASE_URL` доступен текстовый чат с историей в памяти страницы.

## Поток запроса

```text
ChatView / ChatComposer (frontend/src/components/chat/)
  → ChatStore (frontend/src/stores/ChatStore.ts)
  → Next.js same-origin proxy /api/* (frontend/next.config.ts)
  → POST /api/chats/{id}/messages/stream (с PostgreSQL)
    или POST /api/chat/stream (диалог в памяти страницы)
  → сценарий отправки (backend/services/conversation.py):
    повтор хода → пересказ → контекст → модель → сохранение
  → ChatService (backend/services/chat.py): основная модель, запасная, телеметрия
  → ChadClient (backend/integrations/chad.py) или локальный demo-режим
```

## Требования

- [Bun](https://bun.sh/) (управление пакетами и запуск фронтенда)
- [uv](https://docs.astral.sh/uv/) и Python 3.12+ (управление окружением и запуск бэкенда)

## Быстрый старт (demo-режим по умолчанию)

По умолчанию приложение работает с `CHAT_MODE=demo`: бэкенд возвращает предсказуемые локальные ответы через тот же контракт `POST /api/chat` и проверяет передачу истории диалога.

### 1. Запуск бэкенда (`backend/`)

```bash
cd backend
uv sync --locked
uv run uvicorn main:app --reload --host 127.0.0.1 --port 8000
```

После запуска API доступен на `http://127.0.0.1:8000`. `GET /api/health` показывает режим приложения и наличие настройки PostgreSQL.

### 2. Запуск фронтенда (`frontend/`)

В отдельном терминале:

```bash
cd frontend
bun install --frozen-lockfile
bun run dev
```

Откройте `http://127.0.0.1:3000` (или `http://localhost:3000`). Next.js проксирует same-origin запросы из браузера на `BACKEND_URL` (по умолчанию `http://127.0.0.1:8000`).

## Аккаунты и сохранённые чаты

Для локального запуска нужен PostgreSQL и отдельная база проекта. Например, если локальная роль уже имеет право создавать базы:

```bash
createdb -h 127.0.0.1 interview_chat
```

Создайте `.env` из `.env.example`, если файла ещё нет, и добавьте свой DSN:

```dotenv
DATABASE_URL=postgresql+asyncpg://127.0.0.1/interview_chat
```

Если сервер требует отдельную роль и пароль, используйте DSN вида
`postgresql+asyncpg://имя:пароль@127.0.0.1:5432/interview_chat`.
Примените миграции из `backend/` перед запуском или перезапуском API:

```bash
uv run --locked alembic upgrade head
uv run --locked alembic check
```

Откройте приложение, нажмите «Создать аккаунт» и отправьте первое сообщение.
Чат появится в боковой панели. Из неё можно переключать диалоги, переименовывать и удалять их.
Для HTTPS установите `SESSION_COOKIE_SECURE=true`. Для локального HTTP оставьте `false`.

`/api/auth/{register,login,me,logout}` управляет сессией в HttpOnly cookie.
`/api/chats` возвращает чаты текущего пользователя и создаёт новый чат.
`/api/chats/{id}` читает, переименовывает или удаляет чат.
`POST /api/chats/{id}/messages` принимает UUID хода, текст вопроса и необязательное поле `after`:
сколько ходов чата уже есть у клиента. Контекст сервер собирает из БД сам, в ответе приходят
только ходы после `after` (по умолчанию все). UUID позволяет повторить запрос после сбоя без
дубля в истории.
При включённом PostgreSQL исходный `POST /api/chat` тоже требует входа.

Бэкенд использует один асинхронный пул SQLAlchemy на процесс. Dishka выдаёт `AsyncSession`
на запрос, а сервисы управляют транзакциями через `session.begin()`. Чат читается без
блокировки, и пока модель отвечает, транзакция не удерживается. Готовый ход сохраняется
короткой транзакцией на следующую свободную позицию, поэтому два сообщения, отправленные
одновременно из разных вкладок, сохраняются оба; ответ на второе может не учитывать первое.

## Память чата

Контекст для модели собирает сервер, клиент на него не влияет.

- В модель уходят самые свежие реплики в пределах бюджета `CONTEXT_BUDGET_CHARS`
  (по умолчанию 24000 символов) и новый вопрос.
- Когда диалог перестаёт помещаться, старые ходы сворачиваются в пересказ. Его делает та же
  модель перед ответом; пересказ хранится в чате, уходит в модель сообщением с ролью `system`
  и обновляется при следующем переполнении. Дословно после пересказа остаётся не больше
  половины бюджета. За один запрос в пересказ уходит не больше одного бюджета текста, поэтому
  старый длинный чат догоняет постепенно.
- Если пересказ не удался, ответ всё равно даётся: контекст обрезается до бюджета.
- История в БД и в интерфейсе остаётся полной. Без PostgreSQL историю хранит страница:
  сервер обрезает её по тому же бюджету, пересказа нет.

## Запасная модель и телеметрия

Если задана `CHAD_FALLBACK_MODEL`, она отвечает, когда основная модель не дала ни одного
фрагмента ответа из-за таймаута, недоступности или ошибки модели. При ошибке авторизации и
исчерпанной квоте переключения нет: ключ у моделей общий.

Каждая попытка вызова модели пишет в лог одну запись:

```text
INFO:services.chat:{"event": "llm_call", "purpose": "reply", "model": "backup", "fallback": true,
  "outcome": "ok", "ttft_ms": 412, "total_ms": 3050, "prompt_chars": 1830, "reply_chars": 640}
```

`purpose` — `reply` или `summary`; `outcome` — `ok`, код ошибки или `cancelled` (клиент не
дождался ответа).

## Потоковая выдача ответа

`POST /api/chat/stream` и `POST /api/chats/{id}/messages/stream` принимают те же тела, что
обычные эндпоинты, и отвечают `application/x-ndjson`:

```json
{"delta": "При"}
{"delta": "вет"}
{"done": {"message": {"role": "assistant", "content": "Привет"}}}
```

- `done` содержит то же, что вернул бы обычный эндпоинт.
- Ошибка до первого фрагмента — обычный HTTP-ответ `{"detail", "code"}`; после — строка
  `{"error": {"detail", "code"}}`, ход не сохраняется.
- Клиент закрыл соединение посреди ответа — генерация останавливается, ход не сохраняется;
  повтор с тем же UUID начинает заново. Ответ, полученный целиком, сохраняется в любом случае.
- `CHAD_STREAM=false` запрашивает у Chad ответ целиком.

## Реальный режим (`CHAT_MODE=chad`)

В реальном режиме бэкенд отправляет запросы в публичный API Chad (`POST https://ask.chadgpt.ru/api/v1/chat/completions`) с параметрами `model`, `messages` и `stream` (`true` для потоковых эндпоинтов). Серверный ключ `CHAD_API_KEY` передаётся только с бэкенда в заголовке `Authorization: Bearer ...` и никогда не попадает в браузер.

1. Если в репозитории ещё нет `.env`, скопируйте шаблон в корень:

   ```bash
   cp .env.example .env
   ```

2. Укажите параметры в `.env`:

   ```dotenv
   CHAT_MODE=chad
   CHAD_API_KEY=ваш_ключ_chad
   CHAD_MODEL=gpt-6.2-sol
   CHAD_API_BASE_URL=https://ask.chadgpt.ru/api/v1
   CHAD_TIMEOUT_SECONDS=30
   CHAD_FALLBACK_MODEL=   # необязательно: запасная модель
   CHAD_STREAM=true       # необязательно: false отключает потоковый запрос к Chad
   ```

   Актуальные ID доступных текстовых моделей можно проверить запросом к API:

   ```bash
   curl -H "Authorization: Bearer $CHAD_API_KEY" https://ask.chadgpt.ru/api/v1/models
   ```

3. Перезапустите бэкенд. Если при `CHAT_MODE=chad` не заданы `CHAD_API_KEY` или `CHAD_MODEL`, сервер вернёт понятную ошибку конфигурации (`HTTP 500`, `code: "configuration_error"`).

> Реальные `.env`-файлы исключены из Git через `.gitignore`. Не коммитьте ключи в репозиторий.

## Контракт `POST /api/chat` для диалога в памяти

Запрос:

```json
{
  "messages": [
    { "role": "user", "content": "Привет!" }
  ]
}
```

Ответ (`200 OK`):

```json
{
  "message": {
    "role": "assistant",
    "content": "Здравствуйте! Чем могу помочь?"
  }
}
```

Ошибки возвращаются в формате `{"detail": "...", "code": "..."}`.

## Карта кода

| Область | Где смотреть |
| --- | --- |
| Страница и UI-компоненты чата | [frontend/app/page.tsx](frontend/app/page.tsx), [frontend/src/components/chat/](frontend/src/components/chat/) |
| Состояние диалога и повторы (MobX) | [frontend/src/stores/ChatStore.ts](frontend/src/stores/ChatStore.ts) |
| Вызов API и same-origin прокси | [frontend/src/api/chat.ts](frontend/src/api/chat.ts), [frontend/next.config.ts](frontend/next.config.ts) |
| Конфигурация и точка входа FastAPI | [backend/config.py](backend/config.py), [backend/main.py](backend/main.py) |
| Контроллеры и Pydantic-схемы | [backend/controllers/](backend/controllers/) |
| Аккаунты и хранение чатов | [backend/services/accounts.py](backend/services/accounts.py), [backend/services/chat_storage.py](backend/services/chat_storage.py) |
| Сессии, модели и миграции | [backend/db.py](backend/db.py), [backend/models/](backend/models/), [backend/alembic/](backend/alembic/) |
| Сценарий отправки, сбор контекста, формат потока | [backend/services/conversation.py](backend/services/conversation.py), [backend/services/context.py](backend/services/context.py), [backend/controllers/streaming.py](backend/controllers/streaming.py) |
| Вызов модели: demo/chad, запасная модель, телеметрия | [backend/services/chat.py](backend/services/chat.py) |
| HTTP-клиент публичного API Chad | [backend/integrations/chad.py](backend/integrations/chad.py) |

## Проверки и сборка

```bash
# Бэкенд: тесты и линтер
cd backend && uv run pytest -v && uv run ruff check .

# Фронтенд: юнит-тесты стора, проверка типов и продакшен-сборка
cd frontend && bun test && bun run type-check && bun run build
```

Для тестов интеграции создайте отдельную БД и примените ту же миграцию. Из `backend/`:

```bash
createdb -h 127.0.0.1 interview_chat_test
export TEST_DATABASE_URL=postgresql+asyncpg://127.0.0.1/interview_chat_test
DATABASE_URL="$TEST_DATABASE_URL" uv run --locked alembic upgrade head
uv run --locked pytest -v
```

## Как проверить память, запасную модель и поток

1. **Поток.** В demo-режиме из «Быстрого старта» отправьте сообщение: ответ растёт по мере
   генерации.
2. **Пересказ.** Запустите бэкенд с PostgreSQL и `CONTEXT_BUDGET_CHARS=600` и пишите в один
   чат. Через 3–7 сообщений demo-ответ начнёт заканчиваться словами
   `Пересказ в контексте: есть.`; переписка на экране остаётся полной, пересказ лежит в
   `chats.summary`.
3. **Запасная модель.** С ключом Chad укажите в `CHAD_MODEL` несуществующую модель, а в
   `CHAD_FALLBACK_MODEL` рабочую: ответ придёт, в логе будут две записи `llm_call` —
   `outcome: "chad_model_error"` и `fallback: true, outcome: "ok"`.
