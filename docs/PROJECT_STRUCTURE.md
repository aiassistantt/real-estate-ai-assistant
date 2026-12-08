# Структура проекта

Коротко, что где лежит.

## Для заказчика

- `docs/OWNER_GUIDE_RU.md` — как проверить бота и что нажимать.
- `README.md` — общее описание проекта.

## Код

- `app/telegram_bot.py` — Telegram-бот: приём сообщений, кнопки, фото.
- `app/services/agent_search.py` — агентский поиск: память критериев, точные и похожие варианты, подсказки.
- `app/domain/search_criteria.py` — разбор запроса: город, сделка, тип, спальни, бюджет, валюта.
- `app/integrations/property24.py` — поиск и фото Property24 (Кейптаун).
- `app/integrations/propertyfinder.py` — поиск PropertyFinder (Дубай).
- `app/domain/listings.py` — проверка, подходит ли объект под критерии.
- `app/services/dialogue.py` — старый клиентский сценарий WhatsApp (для Telegram сейчас не используется).

## Данные

- `app/models/` — таблицы базы данных.
- `alembic/versions/` — миграции базы.
- `data/knowledge/seed.json` — базовые знания и примеры объектов.

## Проверка

- `tests/` — автоматические тесты.
- `scripts/` — служебные команды: загрузка знаний, проверка настроек, handoff.

## Запуск

- `docker-compose.yml` — API, база, Telegram-бот.
- `Dockerfile` — сборка приложения.
- `.env.example` — пример настроек.
