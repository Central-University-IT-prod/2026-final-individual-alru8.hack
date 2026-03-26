# Runbook: запуск и проверка LOTTY A/B Platform (мой проект)

## Предусловия

Перед тем как я запускаю систему, убеждаюсь, что:

- Docker Engine >= 20.x
- docker-compose >= 2.x (или Docker Desktop)
- Порт 80 на хосте свободен
- Интернет-доступ для скачивания образов (при первом запуске)

## Переменные окружения

| Переменная | Значение по умолчанию | Описание |
|---|---|---|
| `DATABASE_URL` | `REDACTED/lotty` | Строка подключения к PostgreSQL |

## Запуск

```bash
# from project root
docker compose up -d --build
```

### Ожидаемое поведение

1. Контейнер PostgreSQL стартует первым.
2. Контейнер приложения стартует после готовности PostgreSQL.
2. Схема БД инициализируется автоматически (таблицы, индексы).
3. Seed-данные загружаются (пользователи, флаги, типы событий, метрики, демо-эксперименты).
4. Guardrail checker запускается в фоновом потоке.
5. Приложение слушает порт 80.

Время до готовности: **< 10 секунд** (обычно 2-3 секунды).

## Проверка готовности

```bash
# Liveness
curl -s http://localhost/health
# Expected: {"status": "ok"} (HTTP 200)

# Readiness
curl -s http://localhost/ready
# Expected: {"status": "ready"} (HTTP 200)
```

Readiness проверяет подключение к БД. Если БД недоступна — вернёт HTTP 503.

## Проверка базовой работоспособности

### 1. Список пользователей

```bash
curl -s -H "X-API-Key: " http://localhost/api/users | python -m json.tool
```

Expected: JSON с 5 пользователями (admin, alice, bob, charlie, viewer).

### 2. Список флагов

```bash
curl -s -H "X-API-Key: " http://localhost/api/flags | python -m json.tool
```

Expected: 3 флага (button_color, show_recommendations, search_algorithm).

### 3. Decide API (получение дефолта)

```bash
curl -s -X POST http://localhost/api/decide \
  -H "Content-Type: application/json" \
  -d '{"subject_id": "test-user", "flags": ["button_color"]}' | python -m json.tool
```

Expected: `"value": "green"`, `"reason": "default"` (эксперимент 1 в статусе draft).

### 4. Запуск предготовленного эксперимента

```bash
# Эксперимент 2 уже в статусе approved
curl -s -X POST -H "X-API-Key: " \
  http://localhost/api/experiments/2/start | python -m json.tool
```

Expected: `"status": "running"`.

### 5. Decide с активным экспериментом

```bash
curl -s -X POST http://localhost/api/decide \
  -H "Content-Type: application/json" \
  -d '{"subject_id": "u42", "attributes": {"country": "RU"}, "flags": ["show_recommendations"]}' | python -m json.tool
```

Expected: `"reason": "experiment"` (или `"audience_miss"` в зависимости от хеша).

### 6. Отправка событий

```bash
curl -s -X POST -H "X-API-Key: " \
  -H "Content-Type: application/json" \
  http://localhost/api/events \
  -d '{
    "events": [
      {"event_id": "test-ev-1", "event_type": "exposure", "subject_id": "u42", "decision_id": "any-id", "timestamp": "2025-06-01T12:00:00"}
    ]
  }' | python -m json.tool
```

Expected: `"accepted": 1`.

### 7. Отчёт

```bash
curl -s -H "X-API-Key: " \
  "http://localhost/api/experiments/1/report" | python -m json.tool
```

Expected: JSON с вариантами A/B и метриками conversion_rate, error_rate, avg_latency.

### 8. Метрики

```bash
curl -s http://localhost/metrics
```

Expected: текстовый список счётчиков (http_requests_total, decisions_total, events_total).

## Остановка

```bash
docker compose down        # Остановка (данные сохраняются)
docker compose down -v     # Остановка + удаление данных
```

## Тестирование

### Запуск тестов в контейнере

```bash
docker compose exec lotty pytest tests/ -v --cov=. --cov-report=term-missing
```

### Локальный запуск тестов

```bash
pip install -r requirements.txt
DATABASE_URL=postgresql://lotty:lotty@localhost:5432/lotty_test pytest tests/ -v --cov=. --cov-report=term-missing
```

### Линтинг и форматирование

```bash
docker compose exec lotty flake8 .
docker compose exec lotty black --check .
```

## Troubleshooting

| Проблема | Решение |
|---|---|
| Порт 80 занят | Изменить маппинг портов в docker-compose.yml: `"8080:80"` |
| Контейнер не стартует | Проверить логи: `docker compose logs lotty` |
| БД не отвечает | Перезапустить контейнер: `docker compose restart postgres` и затем `docker compose restart lotty` |
| Seed не загрузился | Удалить volume и перезапустить: `docker compose down -v && docker compose up -d --build` |
