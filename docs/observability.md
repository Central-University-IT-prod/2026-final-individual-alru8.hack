# Наблюдаемость и эксплуатация

## Health / Ready

### GET /health
Просто проверяем, жив ли процесс:

```json
{"status": "ok"}
```

### GET /ready
Проверяет, что БД подключена и можно принимать запросы.
Если БД недоступна — 503.

```json
{"status": "ready"}
```

Обычно готовность наступает за 2-5 секунд, гарантированно < 180 сек.

### Docker Healthcheck

```yaml
healthcheck:
  test: ["CMD", "python", "-c", "import urllib.request; urllib.request.urlopen('http://localhost:80/health')"]
  interval: 10s
  timeout: 5s
  retries: 3
  start_period: 15s
```

## Метрики (GET /metrics)

Текстовый формат, похож на Prometheus. Системные счётчики (http_requests_total, http_errors_total) + продуктовые (decisions_total, events_total, reports_generated).

### Системные метрики

```
http_requests_total{method=GET,endpoint=/health,status=200} 42
http_requests_total{method=POST,endpoint=/api/decide,status=200} 1500
http_errors_total{method=POST,endpoint=/api/events,status=400} 3
```

### Продуктовые метрики

```
decisions_total 10500
events_total 35000
events_ingested{event_type=exposure} 12000
events_ingested{event_type=click} 8000
reports_generated 25
decisions_made{count=1} 10500
```

### Пример вызова

```bash
curl -s http://localhost/metrics
```

## Логи

JSON, одна строка на запись. В Docker парсятся нормально.

### Пример лога

```json
{"timestamp": "2025-06-01T12:00:00.123456Z", "level": "INFO", "logger": "lotty", "message": "decision_made", "subject_id": "u42", "flag_key": "button_color", "experiment_id": 1, "variant": "A"}
```

```json
{"timestamp": "2025-06-01T12:01:00.000000Z", "level": "WARNING", "logger": "lotty", "message": "guardrail_triggered", "experiment_id": 1, "metric_key": "error_rate", "threshold": 0.1, "actual_value": 0.15, "action": "pause"}
```

```json
{"timestamp": "2025-06-01T12:00:05.000000Z", "level": "INFO", "logger": "lotty", "message": "events_ingested", "accepted": 10, "duplicated": 2, "rejected": 1}
```

### Поля

| Поле | Описание |
|---|---|
| `timestamp` | ISO 8601 UTC |
| `level` | INFO / WARNING / ERROR |
| `logger` | Имя логгера |
| `message` | Тип события |
| остальные | Контекстные поля |

### Просмотр логов

```bash
docker compose logs lotty
docker compose logs lotty --follow   # в реальном времени
docker compose logs lotty | python -m json.tool  # форматированный
```

## Нагрузка и рост (B9-6)

Сейчас подход простой: PostgreSQL с пулом соединений, батчевая вставка событий, guardrails в фоновом потоке.

PostgreSQL поддерживает конкурентную запись, но при росте >10 GB данных потребуется архивация или партиционирование старых событий (пока не реализовано).

## Индексы (B9-7)

В схеме БД есть индексы на все горячие пути:

```sql
CREATE INDEX idx_events_decision_id ON events(decision_id);           -- JOIN в отчётах
CREATE INDEX idx_events_type_ts ON events(event_type, timestamp);     -- Фильтрация по типу+времени
CREATE INDEX idx_events_subject ON events(subject_id);                -- Поиск по субъекту
CREATE INDEX idx_decisions_experiment ON decisions(experiment_id, created_at);  -- Отчёты
CREATE INDEX idx_decisions_subject_flag ON decisions(subject_id, flag_key);     -- Stickiness
CREATE INDEX idx_decisions_decision_id ON decisions(decision_id);     -- Lookup
CREATE INDEX idx_experiments_flag_status ON experiments(flag_key, status);      -- Decide
CREATE INDEX idx_subject_part_subject ON subject_participation(subject_id);    -- Participation
CREATE INDEX idx_variants_experiment ON variants(experiment_id);       -- Variants lookup
CREATE INDEX idx_reviews_experiment ON reviews(experiment_id);         -- Reviews list
CREATE INDEX idx_notification_log_rule ON notification_log(rule_id, sent_at);  -- Rate limit check
CREATE INDEX idx_notification_log_dedup ON notification_log(dedup_key, sent_at); -- Dedup check
CREATE INDEX idx_learnings_experiment ON learnings(experiment_id);     -- Learning lookup
CREATE INDEX idx_exp_conflict_domain ON experiment_conflict_domains(domain_key); -- Conflict resolve
```

### PostgreSQL MVCC

PostgreSQL использует MVCC для:
- Конкурентных чтений и записей без блокировок
- ACID-транзакций с изоляцией

### Event deduplication

Уникальный индекс на `events.event_id` — O(log N) проверка дубликатов.

## Линтинг и форматирование (B10)

### Линтинг (flake8)

```bash
# В контейнере
docker compose exec lotty flake8 .

# Локально
flake8 .
```

Конфигурация: `.flake8`

```ini
[flake8]
max-line-length = 120
exclude = .git,__pycache__,venv
ignore = E501,W503
```

### Форматирование (black)

```bash
# Проверка
docker compose exec lotty black --check .

# Применение
docker compose exec lotty black .
```

Конфигурация: `pyproject.toml`

```toml
[tool.black]
line-length = 120
target-version = ["py311"]
```

## Guardrail Checker

Daemon thread, стартует вместе с приложением. Каждые 30 сек проходим по running-экспериментам:
если метрика > порога, делаем pause или rollback_to_control.
Всё пишется в `guardrail_triggers` с подробностями (метрика, порог, факт, время, действие).
