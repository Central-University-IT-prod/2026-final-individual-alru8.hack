# Traceability Matrix: LOTTY A/B Platform

## Матрица соответствия задание-критерий-реализация

| ID задания | ID критерия | Проблема/риск | Где реализовано | Как проверяется | Какие данные нужны | Статус |
|---|---|---|---|---|---|---|
| D.4 | B1-1 | Без предусловий жюри не может воспроизвести запуск | [README.md](../README.md), [docs/runbook.md](runbook.md) | Прочитать README, найти предусловия (Docker, порт 80) | — | Реализовано |
| D.4 | B1-2 | Отсутствие точных команд запуска | [docs/runbook.md](runbook.md) | `docker compose up -d --build` | — | Реализовано |
| D.4 | B1-3 | Скрытые ручные шаги | [Dockerfile](../Dockerfile), [seed.py](../seed.py) | Запуск по инструкции без доп. действий | Docker | Реализовано |
| D.4 | B1-4 | Сервисы не стартуют | `app.py`, `db.py` | `curl http://localhost/health` → 200 | — | Реализовано |
| B1 | B1-5 | Сквозной happy-path не проходит | `app.py`, `decide.py` | Сценарий 1 из [demo_scenarios.md](demo_scenarios.md) | seed данные | Реализовано |
| 1.3 | B2-1 | Без эксперимента возвращается не default | `decide.py` → `decide_single()` | `POST /api/decide` для флага без running exp → default | Флаг button_color (exp 1 в draft) | Реализовано |
| 1.3 | B2-2 | Пользователь вне таргетинга получает вариант | `decide.py` → `evaluate_targeting()` | `POST /api/decide` с country=US для exp 2 (таргетинг RU/KZ) | Exp 2 running, subj с country=US | Реализовано |
| 1.3 | B2-3 | При применимости возвращается default | `decide.py` → `decide_single()` | `POST /api/decide` с country=RU для exp 2 → variant | Exp 2 running, subj с country=RU | Реализовано |
| 3.5.1 | B2-4 | Результат меняется без изменения условий | `decide.py` → `compute_bucket()` (SHA256 hash) | 3 одинаковых запроса → одинаковый результат | Любой subject_id | Реализовано |
| 2.2 | B2-5 | Распределение не соответствует весам | `decide.py` → hash-based variant selection | `test_variant_distribution` — 200 запросов → проверка | 200 разных subject_id | Реализовано |
| 2.5 | B3-1 | Переход draft → in_review отсутствует | `app.py` → `submit_review()` | `POST /api/experiments/<id>/submit-review` | Exp в draft | Реализовано |
| 2.4 | B3-2 | При одобрении статус не меняется | `app.py` → `approve_experiment()` | `POST /api/experiments/<id>/approve` при in_review | Exp в in_review, approver | Реализовано |
| 2.4 | B3-3 | Запуск без одобрений | `app.py` → `start_experiment()` → extra check | `POST /api/experiments/<id>/start` при in_review → 409 | Exp без approvals | Реализовано |
| 2.5 | B3-4 | Запрещённые переходы выполняются | `app.py` → `VALID_TRANSITIONS` dict | `POST /api/experiments/<id>/start` при draft → 409 | Exp в draft | Реализовано |
| 0.2 | B3-5 | Неназначенный пользователь может ревьюить | `app.py` → `approve_experiment()`, проверка group membership | Viewer → approve → 403 | Viewer API key | Реализовано |
| 4.2 | B4-1 | Невалидный тип поля принимается | `app.py` → `ingest_events()`, event type validation | POST event с unknown type → rejected | Unknown event type | Реализовано |
| 4.2 | B4-2 | Неполное событие принимается | `app.py` → `ingest_events()`, required fields check | POST event без subject_id → rejected | Event без полей | Реализовано |
| 4.3 | B4-3 | Дубль учитывается как новое | `events.event_id` UNIQUE constraint | POST event с тем же event_id → duplicated: 1 | Повторный event_id | Реализовано |
| 4.1 | B4-4 | Экспозиция не связана с decision_id | `events` table → decision_id column, `decisions` table | POST event с decision_id → хранится связь | decision_id из /api/decide | Реализовано |
| 4.4 | B4-5 | Конверсия без экспозиции учитывается | `app.py` → `_compute_metric_value()`, attribution check | Отчёт: click с requires_exposure=true учитывается только при наличии exposure | Event types с requires_exposure | Реализовано |
| 6.2 | B5-1 | Метрика guardrail не задана | `guardrail_rules` table → metric_key NOT NULL | POST guardrail с metric_key | metric_key | Реализовано |
| 6.2 | B5-2 | Порог не задан | `guardrail_rules` table → threshold NOT NULL | POST guardrail с threshold | threshold | Реализовано |
| 6.3 | B5-3 | Превышение не обнаруживается | `guardrails.py` → `check_guardrails_once()` | Background checker, сравнение actual > threshold | Events с высоким error_rate | Реализовано |
| 6.4 | B5-4 | Действие не выполняется | `guardrails.py` → pause / rollback_to_control | Guardrail trigger → exp status=paused или rollback flag | Events + guardrail config | Реализовано |
| 6.5 | B5-5 | Срабатывание не в аудите | `guardrail_triggers` table | GET /api/experiments/<id>/guardrail-triggers | - | Реализовано |
| 3.6 | B5-6 | Нет ограничения участия | `decide.py` → participation limit check, `participation_policy` table | Политика max_concurrent + cooldown; decide → participation_limit | Policy config | Реализовано |
| 5.2 | B6-1 | Фильтр периода не влияет | `app.py` → `get_report()`, query params start/end | GET report?start=...&end=... | Временное окно | Реализовано |
| 5.3 | B6-2 | Нет разреза по вариантам | `app.py` → `get_report()`, per-variant loop | Report JSON → variants[] с метриками | Exp с 2+ вариантами | Реализовано |
| 5.4 | B6-3 | Метрики не отображаются | `experiment_metrics` → `metrics_catalog` link | Report JSON → metrics{} по каждому варианту | Exp metrics config | Реализовано |
| 2.6 | B6-4 | Исход нельзя зафиксировать | `app.py` → `complete_experiment()`, `experiment_outcomes` | POST complete с outcome | outcome: rollout/rollback/no_effect | Реализовано |
| 2.6 | B6-5 | Решение без обоснования | `app.py` → `complete_experiment()`, comment required | POST complete без comment → 400 | Comment field | Реализовано |
| D.4 | B7-1 | Нейминг неочевидный | Все endpoints, таблицы, функции | Ревью кода — естественные имена | — | Реализовано |
| D.4 | B7-2 | Границы смешаны | `app.py` (routes), `decide.py` (logic), `guardrails.py` (checker), `db.py` (schema) | 4 модуля с ясными границами | — | Реализовано |
| D.6 | B7-3 | Матрица не заполнена | Этот файл | Прочитать traceability_matrix.md | — | Реализовано |
| D.4 | B7-4 | Решения не зафиксированы | [README.md](../README.md) → "Ключевые архитектурные решения" | Прочитать README | — | Реализовано |
| D.4 | B7-5 | C4 Context отсутствует | [docs/c4_diagrams.md](c4_diagrams.md) | Прочитать диаграммы | — | Реализовано |
| D.4 | B7-6 | C4 Container отсутствует | [docs/c4_diagrams.md](c4_diagrams.md) | Прочитать диаграммы | — | Реализовано |
| D.4 | B7-7 | C4 Component отсутствует | [docs/c4_diagrams.md](c4_diagrams.md) | Прочитать диаграммы | — | Реализовано |
| D.4 | B7-8 | Карта репозитория отсутствует | [README.md](../README.md) → "Структура проекта" | Прочитать README | — | Реализовано |
| D.4 | B7-9 | Ограничения не зафиксированы | [README.md](../README.md) → "Ограничения и упрощения" | Прочитать README | — | Реализовано |
| D.4 | B8-1 | Нет негативных тестов | `tests/test_api.py` → 30+ негативных тестов | `pytest -v` — тесты с assert status 400/403/404/409 | — | Реализовано |
| D.4 | B8-2 | Нет интеграционных тестов | `tests/test_api.py` → `TestIntegrationHappyPath` | `pytest -v -k TestIntegrationHappyPath` | — | Реализовано |
| D.4 | B8-4 | Нет отчёта по тестированию | [docs/testing_report.md](testing_report.md) | Прочитать testing_report.md | — | Реализовано |
| 3.7 | B9-1 | Readiness не работает | `app.py` → `ready()` | `curl /ready` → 200 в < 180 сек | — | Реализовано |
| 3.7 | B9-2 | Liveness не работает | `app.py` → `health()` | `curl /health` → 200 | — | Реализовано |
| D.4 | B9-3 | Метрики отсутствуют | `app.py` → `/metrics`, `_counters`, decisions_total, events_total | `curl /metrics` | — | Реализовано |
| D.4 | B9-4 | Логи неструктурированные | `app.py` → `JsonFormatter` | `docker compose logs lotty` → JSON формат | — | Реализовано |
| D.4 | B9-6 | Нет policy для роста данных | [docs/observability.md](observability.md) → Нагрузка и рост | PostgreSQL MVCC, batch ingestion, описание ограничений | — | Реализовано |
| D.4 | B9-7 | Нет мер оптимизации | `db.py` → 14 индексов, PostgreSQL MVCC | Проверка CREATE INDEX в схеме | — | Реализовано |
| D.4 | B10-1 | Линтинг не автоматизирован | `.flake8` config | `flake8 .` | — | Реализовано |
| D.4 | B10-2 | Форматирование не автоматизировано | `pyproject.toml` → [tool.black] | `black --check .` | — | Реализовано |

## Дополнительные фичи (Part C)

### Допфича 1: Конфликтные домены (Section 11)

| ID задания | ID критерия | Проблема/риск | Где реализовано | Как проверяется | Какие данные нужны | Статус |
|---|---|---|---|---|---|---|
| 11.1 | FX-1 | Два эксперимента на одной "поверхности" мешают друг другу, эффекты смешиваются | `decide.py` → конфликтный контроль в `decide_single()`, `_resolve_conflict()`. `app.py` → CRUD endpoints `/api/conflict-domains`, `/api/experiments/<id>/conflict-domains` | 1) Создать домен `checkout`. 2) Назначить два эксперимента (разные флаги) с приоритетами 10 и 1. 3) `/api/decide` для обоих флагов → высокоприоритетный получает вариант, низкоприоритетный → default. 4) Повторить 3 раза → результат стабильный (детерминизм). | Два флага, два running эксперимента в одном домене, разные приоритеты | Реализовано |
| 11.1 | FX-2 | Без документации ограничений конфликтов неясно, как работает tie-breaking | [docs/part_c_features.md](part_c_features.md) → раздел "Конфликтные домены" | Прочитать документацию, проверить описание ограничений и рисков | — | Реализовано |

### Допфича 2: Learnings Library (Section 9)

| ID задания | ID критерия | Проблема/риск | Где реализовано | Как проверяется | Какие данные нужны | Статус |
|---|---|---|---|---|---|---|
| 9.1 | FX-1 | Выводы экспериментов теряются, команды повторяют одни и те же тесты | `app.py` → CRUD `/api/learnings`, поиск `/api/learnings?q=...`, похожие `/api/learnings/<id>/similar`, аудит `learning_audit` table | 1) Создать learning для эксперимента. 2) Обновить — проверить аудит. 3) Поиск по тексту/тегам/outcome. 4) Найти похожие learnings по flag_key/tags/metrics. | Несколько экспериментов с learnings, общие теги и метрики | Реализовано |
| 9.1 | FX-2 | Без документации неясны ограничения поиска и алгоритм похожести | [docs/part_c_features.md](part_c_features.md) → раздел "Learnings Library" | Прочитать документацию, проверить описание границ/рисков | — | Реализовано |

### Допфича 3: Платформа уведомлений (Section 7)

| ID задания | ID критерия | Проблема/риск | Где реализовано | Как проверяется | Какие данные нужны | Статус |
|---|---|---|---|---|---|---|
| 7.1 | FX-1 | Команда не узнаёт о срабатывании guardrail и событиях жизненного цикла без ручного мониторинга | `notifications.py` → каналы (Telegram, Slack, Webhook), dispatch, rate limit, dedup. `app.py` → CRUD `/api/notification-channels`, `/api/notification-rules`, `/api/notification-log`. `guardrails.py` → автоматическая отправка при срабатывании | 1) Создать канал (Telegram/Slack). 2) Создать правило на событие `experiment_running`. 3) Запустить эксперимент → проверить лог уведомлений. 4) Отправить тест → `/api/notifications/test`. 5) Rate limit: повторная отправка → статус `rate_limited`. | Канал, правило, running эксперимент | Реализовано |
| 7.1 | FX-2 | Без документации неясны ограничения каналов и конфигурация rate limiting | [docs/part_c_features.md](part_c_features.md) → раздел "Платформа уведомлений" | Прочитать документацию, проверить описание каналов и ограничений | — | Реализовано |
