# C4 Architecture Diagrams: LOTTY A/B Platform

## C4 Level 1: System Context

```mermaid
C4Context
    title LOTTY A/B Platform — System Context

    Person(analyst, "Аналитик / PM", "Создаёт и управляет экспериментами")
    Person(admin, "Администратор", "Управляет пользователями и настройками")
    Person(approver, "Аппрувер", "Ревьюит и одобряет эксперименты")

    System(lotty, "LOTTY A/B Platform", "Backend для A/B-тестирования: флаги, эксперименты, decide, события, отчёты, guardrails")

    System_Ext(product, "Продукт (приложение)", "Запрашивает значения флагов и отправляет события")

    Rel(analyst, lotty, "Создаёт эксперименты, смотрит отчёты", "REST API")
    Rel(admin, lotty, "Управляет пользователями и правилами", "REST API")
    Rel(approver, lotty, "Одобряет/отклоняет эксперименты", "REST API")
    Rel(product, lotty, "GET decide, POST events", "REST API")
```

## C4 Level 2: Container Diagram

```mermaid
C4Container
    title LOTTY A/B Platform — Containers

    Person(user, "Пользователь платформы")
    System_Ext(product, "Продукт")

    Container_Boundary(platform, "LOTTY Platform") {
        Container(api, "Flask API Server", "Python/Flask", "REST API: auth, CRUD, decide, events, reports")
        ContainerDb(db, "PostgreSQL Database", "PostgreSQL 16", "Хранение: пользователи, флаги, эксперименты, события, решения, метрики")
        Container(guardrail_checker, "Guardrail Checker", "Python Thread", "Фоновая проверка guardrails каждые 30 сек")
    }

    Rel(user, api, "REST API", "HTTP/JSON")
    Rel(product, api, "POST /api/decide, POST /api/events", "HTTP/JSON")
    Rel(api, db, "SQL queries", "psycopg2")
    Rel(guardrail_checker, db, "SQL queries", "psycopg2")
    Rel(guardrail_checker, api, "Обновляет статусы экспериментов", "прямой доступ к БД")
```

## C4 Level 3: Component Diagram (критичный путь: decide → event → report/guardrail)

```mermaid
C4Component
    title Flask API Server — Components (критичный путь)

    Container_Boundary(api, "Flask API Server") {
        Component(routes, "Routes / Middleware", "Flask routes", "HTTP маршруты, auth проверка, метрики запросов")
        Component(decide_engine, "Decide Engine", "decide.py", "Хеширование, таргетинг DSL, выбор варианта, stickiness, participation limits")
        Component(event_processor, "Event Processor", "app.py ingest_events()", "Валидация, дедупликация, батчевая вставка событий")
        Component(report_builder, "Report Builder", "app.py get_report()", "Агрегация метрик по вариантам в окне времени, атрибуция")
        Component(guardrail_module, "Guardrail Module", "guardrails.py", "Вычисление метрик, сравнение с порогами, pause/rollback")
        Component(lifecycle, "Experiment Lifecycle", "app.py transitions", "Управление статусами, ревью, freeze, outcome")
    }

    ContainerDb(db, "PostgreSQL DB")

    Rel(routes, decide_engine, "POST /api/decide")
    Rel(routes, event_processor, "POST /api/events")
    Rel(routes, report_builder, "GET /report")
    Rel(routes, lifecycle, "POST start/pause/complete")

    Rel(decide_engine, db, "SELECT experiments, variants, flags; INSERT decisions")
    Rel(event_processor, db, "INSERT events; SELECT event_types")
    Rel(report_builder, db, "SELECT events JOIN decisions; metrics_catalog")
    Rel(guardrail_module, db, "SELECT events, guardrail_rules; UPDATE experiments; INSERT triggers")
    Rel(lifecycle, db, "UPDATE experiments; INSERT reviews/outcomes")
```

## Критичный поток: decide → event → report

```mermaid
sequenceDiagram
    participant Product as Продукт
    participant API as Flask API
    participant Decide as Decide Engine
    participant DB as PostgreSQL
    participant GR as Guardrail Checker

    Product->>API: POST /api/decide {subject_id, flags}
    API->>Decide: make_decisions()
    Decide->>DB: SELECT flag, experiment, variants
    Decide->>Decide: compute_bucket(hash), evaluate_targeting
    Decide->>DB: INSERT decision (decision_id, variant)
    Decide-->>API: {value, variant, decision_id}
    API-->>Product: JSON response

    Product->>API: POST /api/events [{event_id, decision_id, ...}]
    API->>DB: SELECT event_types (validation)
    API->>DB: INSERT events (dedup check)
    API-->>Product: {accepted, duplicated, rejected}

    Note over GR,DB: Каждые 30 секунд
    GR->>DB: SELECT running experiments + guardrail_rules
    GR->>DB: SELECT events (metric computation)
    GR->>GR: actual_value > threshold?
    GR->>DB: INSERT guardrail_trigger
    GR->>DB: UPDATE experiment status (pause/rollback)

    Product->>API: GET /api/experiments/{id}/report
    API->>DB: SELECT decisions + events (per variant)
    API->>API: Compute metrics (count/ratio/avg/p95)
    API-->>Product: Report JSON {variants, metrics}
```
