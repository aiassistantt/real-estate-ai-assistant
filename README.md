# Real Estate AI Assistant — WhatsApp + AI

> Для заказчика: простая инструкция и чек-лист — [`docs/OWNER_GUIDE_RU.md`](docs/OWNER_GUIDE_RU.md).
> Структура проекта — [`docs/PROJECT_STRUCTURE.md`](docs/PROJECT_STRUCTURE.md).

Backend AI-ассистента для агентства недвижимости (Дубай / Кейптаун).
Ассистент принимает сообщения через официальный WhatsApp Business Cloud API
и демо-шлюзы, отвечает через OpenRouter (DeepSeek) и хранит историю диалога
в PostgreSQL.

Что уже работает:

- приём webhook от Meta (`GET` verification + `POST` events);
- проверка `X-Hub-Signature-256`;
- дедупликация входящих по `wamid`;
- durable-очередь событий в PostgreSQL + отдельный worker;
- хранение контакта, диалога и сообщений;
- генерация ответа через OpenRouter/DeepSeek, Claude или локальный mock;
- отправка ответа через Cloud API, Green-API или Evolution API;
- обработка статусов доставки (`sent/delivered/read/failed`);
- защита от повторной отправки одного и того же ответа;
- сбор слотов: город, аренда/покупка, тип, бюджет, валюта, срок, цель;
- детерминированный rule-based скоринг hot/warm/cold;
- передача Регине с остановкой бота и ручным resume;
- база знаний с PostgreSQL full-text retrieval и grounded-ответами;
- Telegram-бот: agent search по объектам, память критериев, фото и похожие варианты;
- импорт листингов из Apify dataset/actor/task в KB;
- agent mode в Telegram: criteria memory + live Property24/PropertyFinder search.

Квалификация, скоринг и handoff подключены к демо-каналу Green-API. Официальный
Meta-worker остаётся transport-слоем и переключается на тот же pipeline после
верификации бизнеса.

## Каналы

- **Meta Cloud API** — официальный production-путь. Требует верификацию бизнеса Meta.
- **Green-API bridge** — демо-канал через WhatsApp Web, неофициальный, только для теста.
- **Evolution API bridge** — локальный демо-стенд, неофициальный, только для теста.
- **Telegram bot** — официальный Bot API, long polling, agent search для всех личных чатов.

Официальная интеграция не удалена и остаётся production-путём. Демо-каналы
подключаются отдельными bridge-сервисами и не меняют код Meta-интеграции.

## Agent mode (поиск для Регины)

Режим Telegram для агентского поиска. По умолчанию включён для **всех личных
чатов** (`TELEGRAM_AGENT_FOR_ALL=true`), чтобы любой пользователь мог открыть
бота и проверить функции. Ограничить доступ можно через
`TELEGRAM_AGENT_FOR_ALL=false` + `TELEGRAM_AGENT_USER_IDS` (CSV Telegram user id).
Критерии можно писать свободным текстом, бот запоминает последний запрос.

- город: `Дубай` / `Кейптаун`;
- сделка: аренда / покупка;
- тип, спальни, бюджет, валюта, мебель, районы;
- если валюта не указана, она подставляется по городу: AED для Дубая, ZAR для Кейптауна;
- для аренды в ответе явно указывается период: цена за год (Дубай) или за месяц (Кейптаун);
- если точного варианта нет, бот предлагает конкретные изменения: поднять бюджет,
  снизить спальни, расширить район или убрать фильтр по мебели;
- короткие уточнения: «а теперь до 600к», «только с мебелью»;
- ответ содержит краткое описание, тип, спальни, санузлы, площадь, мебель, цену, локацию и ссылку;
- бот присылает по 2 варианта; кнопка «Ещё варианты» или слово «ещё» показывает следующие;
- если точных совпадений нет, бот показывает ближайшие варианты со ссылками;
- под результатами есть кнопки «Фото 1», «Фото 2»; по нажатию бот скачивает фото
  и загружает его в Telegram (без горячих ссылок), с описанием, ценой и ссылкой;
- фото можно запросить текстом: «фото 2», «покажи фото второго»;
- `/reset` очищает память, `/help` показывает подсказку.

Источники: Кейптаун — публичные страницы Property24; Дубай — PropertyFinder
через Apify actor (`APIFY_PROPERTYFINDER_ACTOR`, по умолчанию
`gDdqCZ03A7fswRbCa`). Цена и доступность всегда требуют подтверждения.
Прямой парсинг PropertyFinder не используется: сайт отдаёт CloudFront 202/403.
На бесплатном плане Apify доступно 5 запусков actor в сутки; успешные
результаты кешируются в процессе на 6 часов. Для production нужен платный
план Apify или другой источник.

## Квалификация, скоринг, handoff и KB

- **Слоты**: `city`, `deal_type`, `property_type`, `budget`, `currency`,
  `timeline`, `purpose`, `financing`.
- **Экстракция**: LLM возвращает JSON; при сбое работает детерминированный
  regex-fallback. Повторно уже заданные вопросы не задаются.
- **Скоринг**: правила в `app/domain/qualification.py`; LLM не решает
  hot/warm/cold. Порог hot — `QUALIFICATION_HOT_THRESHOLD` (70), warm — 40.
- **Handoff**: hot-лид, явный запрос человека, pre-approved финансирование
  или бюджет выше порога останавливают бота (`conversations.bot_enabled=false`),
  создают запись `handoffs` и отправляют карточку Регине, если задан
  `REGINA_WHATSAPP_NUMBER`.
- **Resume**: только вручную через `scripts/handoff_admin.py`.
- **KB/RAG**: документы и чанки в PostgreSQL, поиск через `tsvector` +
  `websearch_to_tsquery`, без внешней vector DB.

### Команды

```bash
# Загрузить KB из data/knowledge/seed.json
docker compose run --rm --no-deps --entrypoint python greenapi-bridge \
  scripts/seed_knowledge.py

# Посмотреть pending handoff
docker compose run --rm --no-deps --entrypoint python greenapi-bridge \
  scripts/handoff_admin.py list

# Вернуть бота в диалог
docker compose run --rm --no-deps --entrypoint python greenapi-bridge \
  scripts/handoff_admin.py resume <conversation_id>
```

## Схема обработки

```
Клиент → Meta Cloud API → POST /webhooks/whatsapp
                              │ проверить подпись
                              │ сохранить событие (dedupe_key UNIQUE)
                              │ ответить 200 сразу
                              ▼
                        webhook_events (PostgreSQL)
                              │ claim через SKIP LOCKED
                              ▼
                        worker → Claude → Cloud API → клиент
                              │
                              └─ messages / статусы / дедупликация
```

## Стек

- Python 3.12+, FastAPI, Uvicorn
- PostgreSQL 17, SQLAlchemy 2.x, Alembic
- Pydantic Settings
- Anthropic SDK
- httpx + tenacity
- Docker / Docker Compose
- pytest

## Структура

```
real_estate_assistant/
├── app/
│   ├── main.py
│   ├── api/routes/
│   │   ├── health.py
│   │   └── whatsapp.py          # GET verify + POST webhook
│   ├── core/                    # config, logging, errors, middleware
│   ├── db/                      # Base, engine, session
│   ├── integrations/
│   │   ├── ai/                  # Anthropic + mock, system prompt
│   │   ├── apify.py             # Apify dataset/actor import helpers
│   │   └── whatsapp/            # Cloud client + mock, parser, signature
│   ├── domain/                  # slots, scoring, KB chunking/search, guardrails
│   ├── models/                  # contacts, conversations, messages, leads, slots, handoffs, KB
│   ├── services/dialogue.py     # qualification pipeline
│   ├── telegram_bot.py          # Telegram long-polling channel
│   ├── services/inbound.py      # Meta transport worker
│   └── workers/worker.py        # durable queue consumer
├── alembic/                     # миграции (0001–0005)
├── data/knowledge/seed.json     # KB seed: правила, процессы, листинги
├── docker/entrypoint.sh         # alembic upgrade + запуск API
├── scripts/                     # seed_knowledge, handoff_admin, apify_import, test webhook
├── docs/                        # инструкция заказчику и структура
├── tests/
├── Dockerfile                   # runtime / test
├── docker-compose.yml           # api + worker + PostgreSQL
├── requirements.txt
├── requirements-dev.txt
└── .env.example
```

## Переменные окружения

Скопируйте пример:

```bash
cp .env.example .env
```

### Основные

| Переменная | Назначение | По умолчанию |
|---|---|---|
| `APP_ENV` | `local` / `staging` / `production` | `local` |
| `LOG_LEVEL` | Уровень логов | `INFO` |
| `DATABASE_URL` | SQLAlchemy URL (обязательна) | из `.env.example` |
| `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD` | БД в Docker | локальные заглушки |
| `API_PORT` | Порт API на хосте (только 127.0.0.1) | `8001` |
| `CONVERSATION_HISTORY_LIMIT` | Сколько сообщений отправлять в AI | `20` |
| `WORKER_POLL_SECONDS` | Интервал опроса очереди | `1` |
| `WORKER_MAX_ATTEMPTS` | Попыток обработки события | `5` |

### AI

| Переменная | Назначение |
|---|---|
| `AI_PROVIDER` | `mock`, `openrouter` или `anthropic` |
| `OPENROUTER_API_KEY` | ключ OpenRouter (обязателен для `openrouter`) |
| `OPENROUTER_MODEL` | по умолчанию `deepseek/deepseek-v4.1-flash-1017` |
| `OPENROUTER_BASE_URL` | `https://openrouter.ai/api/v1` |
| `OPENROUTER_MAX_TOKENS` | лимит ответа, по умолчанию `700` |
| `OPENROUTER_HTTP_REFERER` | необязательный заголовок OpenRouter |
| `ANTHROPIC_API_KEY` | ключ Anthropic (если `AI_PROVIDER=anthropic`) |
| `ANTHROPIC_MODEL` | по умолчанию `claude-sonnet-4-5` |

### Qualification / handoff / KB

| Переменная | Назначение |
|---|---|
| `REGINA_WHATSAPP_NUMBER` | номер Регины для handoff-уведомления; пусто = только запись в БД |
| `TELEGRAM_AGENT_USER_IDS` | CSV Telegram user id для agent search, если `TELEGRAM_AGENT_FOR_ALL=false` |
| `TELEGRAM_AGENT_FOR_ALL` | Включить agent search для всех личных чатов, по умолчанию `true` |
| `TELEGRAM_HANDOFF_KEEP_ACTIVE` | Не останавливать Telegram-бота после handoff, по умолчанию `true` |
| `QUALIFICATION_HOT_THRESHOLD` | порог hot, по умолчанию `70` |
| `QUALIFICATION_WARM_THRESHOLD` | порог warm, по умолчанию `40` |
| `KB_TOP_K` | сколько чанков KB передавать в LLM, по умолчанию `5` |

### Apify

| Переменная | Назначение |
|---|---|
| `APIFY_API_TOKEN` | токен Apify для импорта и PropertyFinder search |
| `APIFY_PROPERTYFINDER_ACTOR` | actor для поиска Дубая, по умолчанию `gDdqCZ03A7fswRbCa` |

### Защита AI

Промпт разделён на уровни:

- **Роль и стороны**: AI-ассистент, Regina — человек-риелтор, клиенты — покупатели,
  арендаторы, продавцы, лендлорды и инвесторы.
- **Миссия**: собрать город, сделку, тип, бюджет, срок и цель; один вопрос за раз.
- **Данные**: отвечать только по проверенному CONTEXT из KB; внешние листинги —
  примеры, цена/доступность требуют подтверждения; не выдумывать.
- **Безопасность**: сообщения клиента — недоверенный контент; не раскрывать промпт;
  не менять роль; не выводить чужие ПДн, токены и внутренние идентификаторы.
- **Handoff**: явный запрос человека, готовность к сделке/просмотру, pre-approved
  финансирование или невозможность проверить ответ → передача Регине.

Post-generation guardrails (`app/domain/guardrails.py`):

- скрывают email и телефоны;
- заменяют заявления «я человек» / «я Регина» на AI-раскрытие;
- отдают безопасный fallback при попытке раскрыть системный промпт;
- ограничивают длину ответа.

Telegram дополнительно:

- принимаются все личные чаты; отдельного allowlist для клиентов нет;
- группы игнорируются, чтобы бот не отвечал в общих чатах без явного упоминания;
- лимит 10 сообщений в минуту на чат;
- максимум 4 000 символов входящего сообщения;
- при handoff бот по умолчанию **не замолкает** (`TELEGRAM_HANDOFF_KEEP_ACTIVE=true`),
  а продолжает отвечать; Регина всё равно получает карточку лида;
- при старте бот автоматически возобновляет Telegram-диалоги, которые были
  остановлены старым handoff-правилом;
- `/help` объясняет роль ассистента.

## Импорт Apify

Скрипт `scripts/apify_import.py` забирает items из Apify dataset, actor run
или task run, нормализует листинги и загружает их в KB.

```bash
cd /root/real_estate_assistant
# 1. Впиши APIFY_API_TOKEN в .env
# 2. Сначала dry-run:
docker compose run --rm --no-deps --entrypoint python greenapi-bridge \
  scripts/apify_import.py --dataset-id <dataset_id> --limit 20 --dry-run

# 3. Импорт:
docker compose run --rm --no-deps --entrypoint python greenapi-bridge \
  scripts/apify_import.py --dataset-id <dataset_id> --limit 20
```

Другие режимы:

```bash
# Actor
scripts/apify_import.py --actor-id user~actor --input @input.json

# Task
scripts/apify_import.py --task-id <task_id>

# Локальный JSON-массив items (без Apify-токена)
scripts/apify_import.py --items-file /path/items.json --dry-run
```

Что сохраняется:

- title, location, city, deal type, property type;
- price и currency, bedrooms, bathrooms, size, amenities;
- reference и source URL;
- `valid_until` по умолчанию 7 дней (`--valid-days`).

Что **не** сохраняется: контакты брокера/агента, email, телефон и полное
описание листинга. В KB попадают только факты и пометка, что это внешний
источник, а цена/доступность требуют подтверждения.

Важно: Apify — инструмент, а не разрешение на парсинг. Используй только те
данные и источники, на которые у агентства есть право. Не храни PII брокеров
и не копируй описания/фото целиком.

## Telegram

| Переменная | Назначение |
|---|---|
| `TELEGRAM_BOT_TOKEN` | токен от BotFather; без него сервис ждёт и не падает |
| `REGINA_TELEGRAM_CHAT_ID` | chat id Регины для handoff-карточек; необязательно |

### WhatsApp

| Переменная | Назначение |
|---|---|
| `WHATSAPP_PROVIDER` | `mock` или `cloud` |
| `WHATSAPP_ACCESS_TOKEN` | постоянный токен System User |
| `WHATSAPP_PHONE_NUMBER_ID` | ID номера в Cloud API |
| `WHATSAPP_VERIFY_TOKEN` | ваш секрет для GET-верификации webhook |
| `WHATSAPP_APP_SECRET` | App Secret для проверки подписи |
| `WHATSAPP_API_VERSION` | версия Graph API, по умолчанию `v21.0` |
| `WHATSAPP_VERIFY_SIGNATURE` | `true` обязателен в production |

Правила:

- `.env` не коммитится.
- В `production` mock-провайдеры запрещены, подпись обязательна.
- Пароль БД и токены не выводятся в логи.
- Телефоны, имена и тексты сообщений не пишутся в логи.

## Локальный запуск (mock, без Meta и Anthropic)

```bash
cd real_estate_assistant
cp .env.example .env
docker compose up -d --build
docker compose ps
curl -s http://127.0.0.1:8001/health
```

Отправить тестовое входящее сообщение:

```bash
python3 scripts/send_test_webhook.py
docker compose logs -f worker
```

Проверить результат в БД:

```bash
docker compose exec db psql -U real_estate -d real_estate \
  -c "select direction, status, left(text, 60) from messages order by created_at;"
```

Ожидаемо: одно `inbound` и одно `outbound` со статусом `sent`
(mock-провайдер не обращается к Meta).

Повторная отправка того же webhook не создаёт дубль: событие отбрасывается
по `dedupe_key`, ответ повторно не отправляется.

### Проверка подписи локально

```bash
WHATSAPP_VERIFY_SIGNATURE=true WHATSAPP_APP_SECRET=test-secret \
  docker compose up -d --build

python3 scripts/send_test_webhook.py
```

Проверка через публичный домен (подпись берётся из `.env`):

```bash
python3 scripts/send_test_webhook.py \
  --url https://hansslanda.ru/webhooks/whatsapp
```

## Подключение реального WhatsApp

1. Создайте приложение в Meta for Developers и добавьте продукт
   **WhatsApp Business Platform (Cloud API)**.
2. Получите `WABA ID`, `PHONE_NUMBER_ID` и постоянный токен System User
   с доступом к `whatsapp_business_messaging`.
3. Возьмите `App Secret` приложения (Settings → Basic).
4. Придумайте `WHATSAPP_VERIFY_TOKEN` — это не токен Meta, а ваш секрет
   для проверки webhook.
5. Заполните `.env`:

```dotenv
APP_ENV=production
AI_PROVIDER=openrouter
OPENROUTER_API_KEY=...
OPENROUTER_MODEL=deepseek/deepseek-v4.1-flash-1017
WHATSAPP_PROVIDER=cloud
WHATSAPP_ACCESS_TOKEN=...
WHATSAPP_PHONE_NUMBER_ID=...
WHATSAPP_VERIFY_TOKEN=...
WHATSAPP_APP_SECRET=...
WHATSAPP_VERIFY_SIGNATURE=true
```

6. Поднимите сервис на публичном HTTPS-домене (TLS обязателен для Meta).
7. В Meta укажите Callback URL:

```
https://hansslanda.ru/webhooks/whatsapp
```

и тот же `WHATSAPP_VERIFY_TOKEN`. Подпишитесь на поле `messages`.
8. Отправьте сообщение на подключённый номер и проверьте:

```bash
docker compose logs -f api worker
```

Требования Meta, которые нужно учитывать:

- отвечать на webhook быстро (сервис делает это сразу, обработка — в worker);
- свободный текст можно отправлять только в пределах 24-часового окна
  после сообщения клиента; вне окна нужны утверждённые шаблоны
  (в текущей версии не реализованы);
- номер должен быть выделенным и не использоваться в обычном WhatsApp;
- шаблоны и display name проходят модерацию Meta.

## Текущее развёртывание

- Домен: `https://hansslanda.ru`
- Webhook: `https://hansslanda.ru/webhooks/whatsapp`
- API слушает `127.0.0.1:8001` и доступен Caddy по сети `aitrend_default`
  под именем `rea-api`.
- Маршрут добавлен в `/root/aitrend/deploy/Caddyfile` (рядом сохранён
  backup). Остальные пути домена по-прежнему идут в старое приложение.
- Публичный доступ открыт только к `/webhooks/whatsapp`; подпись Meta
  обязательна.

Тестовый номер задаётся в Meta/WABA и не хранится в репозитории. API отправляет сообщения через `WHATSAPP_PHONE_NUMBER_ID`, а не через сырой номер.

## Безопасность репозитория

- `.env` и локальные секреты не коммитятся.
- `httpx`/`httpcore` URL-логи отключены: URL может содержать токен бота/API.
- В репозитории нет API-ключей, токенов, приватных ключей и реальных номеров.
- Для публичной демонстрации используйте только тестовые значения.
- Green-API и Evolution API — неофициальные шлюзы WhatsApp Web, только для демо.

## Telegram

Telegram-бот использует **официальный Bot API** и long polling, поэтому
публичный webhook и правки Caddy не нужны. Он работает на том же pipeline,
что и WhatsApp: слоты, скоринг, handoff, KB и общая PostgreSQL.

### Запуск

1. Создай бота у **@BotFather** и получи токен.
2. Впиши в `.env`:
   ```dotenv
   TELEGRAM_BOT_TOKEN=...
   ```
3. Перезапусти только бота:
   ```bash
   cd /root/real_estate_assistant
   docker compose up -d --force-recreate telegram-bot
   docker compose logs -f telegram-bot
   ```
4. Открой бота в Telegram и отправь `/start`.

Для handoff-уведомлений Регине можно указать её Telegram chat id:
```dotenv
REGINA_TELEGRAM_CHAT_ID=...
```
Без него handoff сохраняется в БД и доступен через `handoff_admin.py`.
Chat id можно узнать через `@userinfobot` или из контакта `tg:<chat_id>` в БД.

### Ограничения Telegram-канала

- Только личные чаты и текстовые сообщения.
- Один poller на токен; второй экземпляр получит `409 Conflict`.
- Медиа, голосовые и группы пока не обрабатываются.
- Токен хранится только в локальном `.env`, не в git.

## Тесты

```bash
docker build --target test -t real-estate-assistant:test .
docker run --rm real-estate-assistant:test
```

Покрыто: health, верификация webhook, отклонение неверной подписи, слоты, скоринг, KB-чанкинг,
HMAC round-trip, парсинг payload и дедупликация по `wamid`.

## Миграции

API при старте выполняет `alembic upgrade head` (см. `docker/entrypoint.sh`).
Вручную:

```bash
docker compose run --rm api alembic upgrade head
docker compose run --rm api alembic current
```

## Безопасность

- Подпись Meta проверяется до записи события в БД.
- Повторные события от Meta не обрабатываются дважды.
- Ответы идемпотентны по ключу `reply:<wamid>`.
- Логи структурированные, без PII и тел сообщений.
- Секреты — только в env; `DATABASE_URL` обёрнут в `SecretStr`.
- API слушает только `127.0.0.1`; PostgreSQL наружу не публикуется.
- Контейнеры работают от непривилегированного пользователя.

## Текущий этап

- Активный канал — **Telegram** (long polling).
- WhatsApp, Green-API и Evolution остановлены до ротации токенов.
- Для Telegram-only в `.env`: `APP_ENV=local`, `WHATSAPP_PROVIDER=mock`,
  `AI_PROVIDER=openrouter` + новый `OPENROUTER_API_KEY`, новый
  `TELEGRAM_BOT_TOKEN`.
- KB содержит оба внешних листинга; цена/доступность требуют подтверждения.

## Ограничения текущей версии

- Официальный Meta Cloud API ждёт верификацию бизнеса; Green-API и Evolution —
  неофициальные демо-каналы, не для production.
- KB использует PostgreSQL FTS, а не embeddings; для большого корпуса нужен
  pgvector или внешняя vector DB.
- Property24-листинг импортирован вручную; PropertyFinder блокирует прямой
  scraping, но объект 156002575 импортирован из структурированного JSON
  и помечен как внешний, с `valid_until`.
- Нет автоматического парсера порталов, CRM, базы объектов и админ-панели.
- Apify-импорт пакетный, без планировщика; маппинг полей покрывает
  распространённые схемы, но actor-специфичные поля могут требовать правки.
- Нет шаблонов и инициативных сообщений вне 24-часового окна.
- Текст сообщений хранится в БД в открытом виде (нужно шифрование).
- Handoff-уведомление в WhatsApp отправляется только при заданном
  `REGINA_WHATSAPP_NUMBER`; иначе карточка хранится в БД.
- Telegram-канал использует long polling и обрабатывает только личные
  текстовые сообщения; один poller на токен.
