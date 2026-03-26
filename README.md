# LOTTY A/B Platform

Это бэкенд для A/B‑тестирования, который я написал на Flask + PostgreSQL. Он позволяет мне и другим создавать feature flags, запускать эксперименты, собирать события и получать отчёты.

## Стек

В проекте использую:

- Python 3.11, Flask
- PostgreSQL 16 (отдельным контейнером через docker-compose)
- psycopg2-binary
- Docker + docker-compose
- Pytest + pytest-cov

## Быстрый старт

### Предусловия

- Docker и docker-compose
- Свободный порт 80

### Запуск

```bash
# from the project root (alru-8-hack-main)
docker compose up -d --build
```
Всё поднимется за пару секунд. PostgreSQL стартует автоматически через docker-compose, схема БД инициализируется сама, демо-данные (пользователи, флаги, эксперименты) загружаются при первом старте.

### Проверка

```bash
curl http://localhost/health   # {"status": "ok"}
curl http://localhost/ready    # {"status": "ready"}
```

### Остановка

```bash
docker compose down       # данные PostgreSQL сохраняются в volume
docker compose down -v    # полная очистка (включая данные БД)
```

## Структура

```
# project root structure
├── app.py           # Все API-маршруты (Flask)
├── db.py            # Схема PostgreSQL, подключение через psycopg2
├── decide.py        # Хеш-бакетинг, таргетинг, выбор варианта
├── guardrails.py    # Фоновая проверка метрик
├── notifications.py # Уведомления (Telegram/Slack/Webhook, пока mock)
├── seed.py          # Демо-данные
├── requirements.txt
├── Dockerfile
├── docker-compose.yml
├── .flake8          # Линтер
├── pyproject.toml   # black + pytest
├── tests/
│   └── test_api.py  # 123 теста
└── docs/
    ├── runbook.md
    ├── demo_scenarios.md
    ├── testing_report.md
    ├── observability.md
    ├── traceability_matrix.md
    ├── part_c_features.md
    └── c4_diagrams.md
```

## Seed-данные

Я подготовил демо-набор, который загружается при первом старте:

- **Пользователи**: admin, alice (experimenter), bob и charlie (approvers), viewer
- **Флаги**: `button_color` (string), `show_recommendations` (bool), `search_algorithm` (string)
- **Типы событий**: exposure, click, purchase, error, page_load
- **Метрики**: conversion_rate, error_rate, avg_latency и др.
- **Эксперименты**: «Button Color A/B Test» (draft), «Recommendations Test» (approved, с таргетингом RU/KZ)
- **50 решений** с событиями для отчётов

API-ключи для проверки: `admin-key-001`, `exp-key-001`, `approver-key-001`, `approver-key-002`, `viewer-key-001`. 

## Аутентификация

Все эндпоинты (кроме /health, /ready, /metrics) требуют `X-API-Key`:

```bash
curl -H "X-API-Key: " http://localhost/api/flags
```

Я использовал упрощённую схему — без JWT и паролей. Для продакшена, естественно, потребуется нормальное решение.

## Ключевые API

| Метод | Путь | Описание |
|---|---|---|
| GET | `/health` | Liveness check |
| GET | `/ready` | Readiness check |
| GET | `/metrics` | Экспорт метрик |
| POST | `/api/decide` | Получить значения флагов для пользователя |
| POST | `/api/events` | Батч-загрузка событий |
| GET | `/api/experiments/<id>/report` | Отчёт по эксперименту |
| POST | `/api/flags` | Создать feature flag |
| POST | `/api/experiments` | Создать эксперимент |
| POST | `/api/experiments/<id>/approve` | Одобрить эксперимент |
| POST | `/api/experiments/<id>/start` | Запустить эксперимент |
| POST | `/api/experiments/<id>/complete` | Завершить с решением |

### Part C: Допфичи

| Метод | Путь | Описание |
|---|---|---|
| POST | `/api/conflict-domains` | Создать конфликтный домен |
| PUT | `/api/experiments/<id>/conflict-domains` | Назначить домены и приоритет |
| POST | `/api/learnings` | Создать learning для эксперимента |
| GET | `/api/learnings?q=…&tag=…&outcome=…` | Поиск learnings |
| GET | `/api/learnings/<id>/similar` | Найти похожие learnings |
| POST | `/api/notification-channels` | Создать канал уведомлений |
| POST | `/api/notification-rules` | Создать правило уведомлений |
| GET | `/api/notification-log` | Лог отправленных уведомлений |

Полный список — см. [docs/runbook.md](docs/runbook.md).

## Тестирование

```bash
# Локально
pip install -r requirements.txt
pytest tests/ -v --cov=. --cov-report=term-missing

# Линтинг
flake8 .

# Форматирование
black --check .
```

## Основные архитектурные решения и почему так

1. **Монолит на Flask** — один сервис + PostgreSQL. Для олимпиадного масштаба нормально, деплой простой.
2. **PostgreSQL 16** — полноценная СУБД, ACID-транзакции, concurrent writes без блокировок.
3. **Детерминированный хеш** — `SHA256(subject:experiment:version)` — пользователь всегда получает один вариант.
4. **Daemon thread для guardrails** — каждые 30 сек проверяем метрики. Не идеально (polling), но работает и не усложняет архитектуру.
5. **Participation policy** — глобальный лимит на количество одновременных экспериментов на пользователя + cooldown.
6. **Fallback approver** — если для experimenter нет явной группы, любой approver может одобрить.

## Ограничения (честно)

- **Метрики в памяти** — счётчики запросов теряются при рестарте.
- **Нет горизонтального масштабирования** — один экземпляр, одна БД.
- **Guardrails polling** — задержка до 30 секунд, не real-time.
- **Нет UI** — только API.
- **Уведомления mock** — Telegram/Slack не отправляются реально, только логируются.
- **PostgreSQL обязателен** — нужен отдельный контейнер/сервис для БД.

_По поводу использования LLM:_ я дорабатывал части документации (README, docs, сценарии) и некоторые тесты с помощью LLM; основной код тестов и самого сервиса написан мной вручную, всю логику смогу объяснить без проблем. 

## Документация

- [Runbook](docs/runbook.md)
- [Demo Scenarios](docs/demo_scenarios.md)
- [Testing Report](docs/testing_report.md)
- [Observability](docs/observability.md)
- [Traceability Matrix](docs/traceability_matrix.md)
- [Part C Features](docs/part_c_features.md) — Конфликтные домены, Learnings Library, Уведомления
