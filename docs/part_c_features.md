# Part C Features — LOTTY A/B Platform

## Реализованные допфичи

Реализованы 3 допфичи из части C задания:

1. **Конфликтные домены** (Section 11) — mutual exclusion, priority tiers, deterministic tie-breaking
2. **Learnings Library** (Section 9) — база знаний экспериментов, поиск, похожие эксперименты
3. **Платформа уведомлений** (Section 7) — Telegram, Slack, Webhook каналы, правила, rate limit

---

## 1. Конфликтные домены (Conflict Domains)

### 1.1 Назначение

Решает проблему: два разных эксперимента изменяют одну и ту же "поверхность" продукта (checkout page, search ranking, home banner). Без контроля эффекты смешиваются и результаты неинтерпретируемы.

### 1.2 Как работает

- **Домен** — именованная зона конфликта (`checkout`, `search_ranking`, `home_banner`).
- **Эксперимент** может быть привязан к одному или нескольким доменам.
- **Приоритет** (0..N) задаёт порядок разрешения конфликтов (больше = важнее).
- В момент `/api/decide`, если несколько running-экспериментов имеют общий домен:
  - Побеждает эксперимент с **наибольшим приоритетом**.
  - При равном приоритете — **детерминированный hash-based tie-break** (SHA-256 от `subject_id + pair_of_experiment_ids`).
  - Проигравший эксперимент получает `reason: "conflict_domain_lost"`, возвращается default value.

### 1.3 API

| Метод | Путь | Описание |
|---|---|---|
| POST | `/api/conflict-domains` | Создать домен |
| GET | `/api/conflict-domains` | Список доменов |
| GET | `/api/conflict-domains/<key>` | Детали домена + привязанные эксперименты |
| PUT | `/api/experiments/<id>/conflict-domains` | Назначить домены и приоритет эксперименту |
| GET | `/api/experiments/<id>/conflict-domains` | Текущие домены эксперимента |

### 1.4 Ограничения и риски

1. **Заморозка после старта**: после перехода в `running` / `paused` нельзя менять домены и приоритет (защита от манипуляций на лету).
2. **Взаимоисключение, не слои**: система реализует `mutual exclusion` (один победитель на домен), а не слоёную модель (layers). Для сложных сценариев с ортогональными и взаимоисключающими слоями потребуется расширение.
3. **Ставки не реализованы**: `competitive bidding` (11.4.2) не реализован — используется priority + deterministic tiebreak.
4. **Tie-break зависит от пары experiment IDs**: при добавлении/удалении эксперимента в домене tie-break для конкретного subject может измениться.
5. **Scope = batch decide**: конфликты разрешаются в рамках одного вызова `/api/decide`. Если два отдельных вызова запрашивают разные флаги, каждый видит только свои домены.

### 1.5 Демо-сценарий

```bash
# 1. Создать домен
curl -X POST http://localhost/api/conflict-domains \
  -H "X-API-Key: admin-key-001" \
  -d '{"key":"checkout","name":"Checkout Flow"}'

# 2. Назначить двум экспериментам одинаковый домен, разные приоритеты
curl -X PUT http://localhost/api/experiments/1/conflict-domains \
  -H "X-API-Key: exp-key-001" \
  -d '{"domain_keys":["checkout"],"priority":10}'

curl -X PUT http://localhost/api/experiments/2/conflict-domains \
  -H "X-API-Key: exp-key-001" \
  -d '{"domain_keys":["checkout"],"priority":1}'

# 3. Decide — высокий приоритет побеждает
curl -X POST http://localhost/api/decide \
  -d '{"subject_id":"user-42","flags":["button_color","show_recommendations"]}'
# → button_color=experiment variant, show_recommendations=default (conflict lost)
```

---

## 2. Learnings Library (База знаний)

### 2.1 Назначение

Решает проблему: выводы экспериментов теряются, команды повторяют одни и те же тесты. Библиотека сохраняет структурированные записи о каждом эксперименте и позволяет находить похожие.

### 2.2 Что хранится

Для каждого эксперимента:
- **Гипотеза** — что хотели проверить
- **Результат** — краткий итог (rollout / rollback / no_effect)
- **Основная метрика** — по какой метрике судили
- **Guardrails** — какие использовались
- **Теги контекста** — `["checkout", "mobile", "pricing"]`
- **Сегмент** — описание аудитории
- **Заметки** — инсайты и выводы
- **Ссылки** — на report и тикеты
- **Аудит** — кто/когда создал/изменил запись

### 2.3 Поиск

- **Полнотекстовый**: по гипотезе, заметкам, названию эксперимента (`?q=carousel`)
- **Фильтры**: по flag_key, outcome, тегу
- **Похожие**: алгоритм scoring по совпадению flag_key, тегов, основной метрики, outcome

### 2.4 Алгоритм похожести

| Признак | Score |
|---|---|
| Совпадение flag_key | +3 |
| Каждый общий тег | +2 |
| Совпадение primary_metric | +2 |
| Совпадение outcome | +1 |

Результат сортируется по score DESC, возвращается top-10.

### 2.5 API

| Метод | Путь | Описание |
|---|---|---|
| POST | `/api/learnings` | Создать learning для эксперимента |
| PUT | `/api/learnings/<id>` | Обновить learning |
| GET | `/api/learnings` | Список с фильтрами и поиском |
| GET | `/api/learnings/<id>` | Детали + аудит |
| GET | `/api/learnings/<id>/similar` | Найти похожие |
| GET | `/api/experiments/<id>/learning` | Learning конкретного эксперимента |

### 2.6 Ограничения и риски

1. **Один learning на эксперимент**: не поддерживаются множественные записи для одного эксперимента.
2. **Похожесть на основе точного совпадения**: алгоритм не использует NLP/эмбеддинги, а работает на точных совпадениях тегов и ключей.
3. **Полнотекстовый поиск = LIKE**: для малых объёмов (до ~10k записей) PostgreSQL LIKE достаточен. Для масштабирования потребуется GIN/tsvector индексы или ElasticSearch.
4. **Нет обязательности заполнения**: политика "нельзя закрыть без learning" не активирована по умолчанию.
5. **Нет категоризации**: типы изменений (UI/algorithmic/pricing) не формализованы как enums.

### 2.7 Демо-сценарий

```bash
# 1. Создать learning
curl -X POST http://localhost/api/learnings \
  -H "X-API-Key: exp-key-001" \
  -d '{
    "experiment_id": 1,
    "hypothesis": "Blue button increases CTR",
    "result_summary": "Blue +15% CTR vs green",
    "outcome": "rollout",
    "context_tags": ["checkout", "button", "ctr"],
    "notes": "Strong effect on mobile, neutral on desktop"
  }'

# 2. Поиск по тексту
curl "http://localhost/api/learnings?q=button" -H "X-API-Key: "

# 3. Найти похожие
curl "http://localhost/api/learnings/1/similar" -H "X-API-Key: "
```

---

## 3. Платформа уведомлений (Notifications)

### 3.1 Назначение

Решает проблему: без уведомлений команда узнаёт о срабатывании guardrail или изменении статуса эксперимента только при ручном мониторинге.

### 3.2 Каналы доставки

| Канал | Конфигурация | Статус |
|---|---|---|
| **Telegram** | `chat_id`, `bot_token` | Mock (логируется, не отправляется реально) |
| **Slack** | `webhook_url`, `channel` | Mock (логируется) |
| **Webhook** | `url` | Mock (логируется) |

Архитектура: единый интерфейс `BaseChannel.send(config, message)`. Для добавления нового канала достаточно создать класс-наследник и зарегистрировать в `CHANNEL_ADAPTERS`.

### 3.3 Триггеры

| Событие | Severity | Описание |
|---|---|---|
| `experiment_running` | info | Эксперимент запущен |
| `experiment_paused` | warning | Эксперимент приостановлен |
| `experiment_completed` | info | Эксперимент завершён |
| `guardrail_triggered` | critical | Guardrail сработал |
| `test_notification` | info | Тестовое уведомление |
| `*` (wildcard) | any | Правило срабатывает на любое событие |

### 3.4 Правила уведомлений

Каждое правило включает:
- **Источник** (`source_type`): `all` / `experiment` (+ `source_id` для конкретного)
- **Событие** (`event_trigger`): тип триггера
- **Severity**: `info` / `warning` / `critical`
- **Канал** (`channel_key`): куда отправлять
- **Шаблон** (`template`): форматирование с переменными `{experiment_name}`, `{metric_key}`, etc.
- **Rate limit** (`rate_limit_seconds`): минимальный интервал между уведомлениями

### 3.5 Защита от спама

1. **Rate limiting**: за `rate_limit_seconds` не отправляется больше одного уведомления по одному правилу.
2. **Дедупликация**: MD5 hash от `rule_id + event_trigger + context` → одинаковые сообщения в окне не повторяются.
3. **Логирование**: все попытки (sent / failed / rate_limited / deduplicated) записываются в `notification_log`.

### 3.6 API

| Метод | Путь | Описание |
|---|---|---|
| POST | `/api/notification-channels` | Создать канал |
| GET | `/api/notification-channels` | Список каналов |
| PUT | `/api/notification-channels/<key>` | Обновить канал |
| POST | `/api/notification-rules` | Создать правило |
| GET | `/api/notification-rules` | Список правил |
| PUT | `/api/notification-rules/<id>` | Обновить правило |
| GET | `/api/notification-log` | Лог уведомлений (фильтры: channel, status, limit) |
| POST | `/api/notifications/test` | Отправить тестовое уведомление |

### 3.7 Ограничения и риски

1. **Mock-каналы**: Telegram/Slack/Webhook не выполняют реальные HTTP-запросы. Вся отправка логируется в structured logs и `notification_log` таблице. Для production нужно добавить реальные HTTP-клиенты (aiohttp/requests).
2. **Синхронная отправка**: уведомления отправляются синхронно. При большом количестве правил/каналов это может замедлить ответ API. Рекомендуется background queue (Celery, RQ).
3. **Нет группировки**: если за секунду сработало 10 guardrails, каждый отправит отдельное уведомление (с учётом rate limit).
4. **Нет шаблонов уведомлений по каналам**: один и тот же текст идёт во все каналы. Для production можно добавить channel-specific formatting (Markdown для Slack, HTML для Telegram).
5. **Rate limit — per-rule**: два разных правила с одинаковым каналом обрабатываются независимо.

### 3.8 Демо-сценарий

```bash
# 1. Создать Telegram канал
curl -X POST http://localhost/api/notification-channels \
  -H "X-API-Key: admin-key-001" \
  -d '{"key":"team-tg","channel_type":"telegram","config":{"chat_id":"-100123","bot_token":"123:ABC"}}'

# 2. Создать правило для guardrail alerts
curl -X POST http://localhost/api/notification-rules \
  -H "X-API-Key: admin-key-001" \
  -d '{
    "name":"Guardrail Alert",
    "event_trigger":"guardrail_triggered",
    "channel_key":"team-tg",
    "severity":"critical",
    "rate_limit_seconds":300
  }'

# 3. Создать правило для lifecycle events
curl -X POST http://localhost/api/notification-rules \
  -H "X-API-Key: admin-key-001" \
  -d '{
    "name":"Experiment Status",
    "event_trigger":"experiment_running",
    "channel_key":"team-tg",
    "severity":"info"
  }'

# 4. Запустить эксперимент → проверить лог
curl http://localhost/api/notification-log -H "X-API-Key: "

# 5. Тестовое уведомление
curl -X POST http://localhost/api/notifications/test \
  -H "X-API-Key: admin-key-001" \
  -d '{"channel_key":"team-tg","message":"Hello from LOTTY!"}'
```
