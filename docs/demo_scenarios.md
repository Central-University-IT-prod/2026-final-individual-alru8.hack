# Demo Scenarios: LOTTY A/B Platform

(каждый сценарий привязан к критериям B1..B6, остальные проверяются через документацию и тесты)

Все сценарии выполняются через curl после `docker compose up -d --build`.

## Сценарий 1: Happy Path (B1-5, B2, B3, B4, B6)

# заполнение полного пути — см. runbook и testing_report

```bash
# 1. Создать флаг
curl -s -X POST -H "X-API-Key: admin-key-001" -H "Content-Type: application/json" \
  http://localhost/api/flags \
  -d '{"key": "checkout_layout", "flag_type": "string", "default_value": "classic"}'

# 2. Создать метрику для отчёта
curl -s -X POST -H "X-API-Key: " -H "Content-Type: application/json" \
  http://localhost/api/metrics \
  -d '{"key": "demo_conv_rate", "name": "Demo Conversion Rate", "aggregation": "ratio", "numerator_event": "purchase", "denominator_event": "exposure"}'

# 3. Создать эксперимент
curl -s -X POST -H "X-API-Key: " -H "Content-Type: application/json" \
  http://localhost/api/experiments \
  -d '{
    "flag_key": "checkout_layout",
    "name": "Checkout Layout v2 Test",
    "audience_pct": 40,
    "variants": [
      {"name": "control", "value": "classic", "weight": 20, "is_control": true},
      {"name": "treatment", "value": "modern", "weight": 20}
    ],
    "metric_keys": ["demo_conv_rate", "error_rate"],
    "primary_metric_key": "demo_conv_rate"
  }'
# Запомнить id эксперимента (допустим, 3)

# 4. Отправить на ревью
curl -s -X POST -H "X-API-Key: " http://localhost/api/experiments/3/submit-review

# 5. Одобрить (Bob)
curl -s -X POST -H "X-API-Key: " -H "Content-Type: application/json" \
  http://localhost/api/experiments/3/approve \
  -d '{"comment": "Config looks correct, approved."}'

# 6. Запустить
curl -s -X POST -H "X-API-Key: " http://localhost/api/experiments/3/start

# 7. Получить решения для пользователей
for i in $(seq 1 10); do
  curl -s -X POST -H "Content-Type: application/json" \
    http://localhost/api/decide \
    -d "{\"subject_id\": \"demo-user-$i\", \"flags\": [\"checkout_layout\"]}"
  echo
done

# 8. Отправить события (exposure + purchase для части)
# (используйте decision_id из шага 7)

# 9. Получить отчёт
curl -s -H "X-API-Key: " "http://localhost/api/experiments/3/report" | python -m json.tool

# 10. Завершить эксперимент
curl -s -X POST -H "X-API-Key: " -H "Content-Type: application/json" \
  http://localhost/api/experiments/3/complete \
  -d '{"outcome": "rollout", "winner_variant": "treatment", "comment": "Modern layout showed +12% conversion with stable error rate."}'
```

## Сценарий 2: Default при отсутствии эксперимента (B2-1)

```bash
# Флаг button_color существует, эксперимент 1 в draft — не running
curl -s -X POST -H "Content-Type: application/json" \
  http://localhost/api/decide \
  -d '{"subject_id": "u-001", "flags": ["button_color"]}'
# Expected: "value": "green", "reason": "default"
```

## Сценарий 3: Default при промахе таргетинга (B2-2)

```bash
# Запустить эксперимент 2 (таргетинг: country in [RU, KZ])
curl -s -X POST -H "X-API-Key: " http://localhost/api/experiments/2/start

# Пользователь из US — не пройдёт таргетинг
curl -s -X POST -H "Content-Type: application/json" \
  http://localhost/api/decide \
  -d '{"subject_id": "u-us-001", "attributes": {"country": "US"}, "flags": ["show_recommendations"]}'
# Expected: "reason": "targeting_miss"
```

## Сценарий 4: Variant при прохождении таргетинга (B2-3)

```bash
# Пользователь из RU
curl -s -X POST -H "Content-Type: application/json" \
  http://localhost/api/decide \
  -d '{"subject_id": "u-ru-042", "attributes": {"country": "RU"}, "flags": ["show_recommendations"]}'
# Expected: "reason": "experiment" (или "audience_miss" в зависимости от хеша)
```

## Сценарий 5: Детерминизм (B2-4)

```bash
# Один и тот же запрос 3 раза
for i in 1 2 3; do
  curl -s -X POST -H "Content-Type: application/json" \
    http://localhost/api/decide \
    -d '{"subject_id": "deterministic-user", "attributes": {"country": "RU"}, "flags": ["show_recommendations"]}'
  echo
done
# Expected: все 3 ответа идентичны по value и variant
```

## Сценарий 6: Жизненный цикл эксперимента (B3)

```bash
# Создать флаг
curl -s -X POST -H "X-API-Key: " -H "Content-Type: application/json" \
  http://localhost/api/flags \
  -d '{"key": "lc_flag", "flag_type": "boolean", "default_value": "false"}'

# Создать эксперимент (draft)
curl -s -X POST -H "X-API-Key: " -H "Content-Type: application/json" \
  http://localhost/api/experiments \
  -d '{"flag_key": "lc_flag", "name": "Lifecycle demo", "audience_pct": 100, "variants": [{"name": "A", "value": "true", "weight": 100, "is_control": true}]}'

# B3-1: draft -> in_review
curl -s -X POST -H "X-API-Key: " http://localhost/api/experiments/4/submit-review

# B3-3: Попытка запуска без approval — fail
curl -s -X POST -H "X-API-Key: " http://localhost/api/experiments/4/start
# Expected: 409

# B3-2: in_review -> approved
curl -s -X POST -H "X-API-Key: " -H "Content-Type: application/json" \
  http://localhost/api/experiments/4/approve -d '{"comment": "OK"}'

# B3-4: Попытка перехода draft -> running (невалидный)
# (эксперимент уже approved, этот переход невозможен; создайте новый для демо)

# B3-5: Viewer не может approve
curl -s -X POST -H "X-API-Key: " -H "Content-Type: application/json" \
  http://localhost/api/experiments/4/approve -d '{"comment": "nope"}'
# Expected: 403
```

## Сценарий 7: Валидация и дедупликация событий (B4)

```bash
# B4-1: Невалидный тип события
curl -s -X POST -H "X-API-Key: " -H "Content-Type: application/json" \
  http://localhost/api/events \
  -d '{"events": [{"event_id": "bad-1", "event_type": "UNKNOWN", "subject_id": "u1", "timestamp": "2025-01-01T00:00:00"}]}'
# Expected: rejected: 1

# B4-2: Пропущены обязательные поля
curl -s -X POST -H "X-API-Key: " -H "Content-Type: application/json" \
  http://localhost/api/events \
  -d '{"events": [{"event_id": "bad-2"}]}'
# Expected: rejected: 1

# B4-3: Дедупликация
curl -s -X POST -H "X-API-Key: " -H "Content-Type: application/json" \
  http://localhost/api/events \
  -d '{"events": [{"event_id": "ev-exp-0001", "event_type": "exposure", "subject_id": "u1", "decision_id": "d1", "timestamp": "2025-01-01T00:00:00"}]}'
# Expected: duplicated: 1 (seed data already has ev-exp-0001)

# B4-4, B4-5: Атрибуция по decision_id — проверяется через отчёт
```

## Сценарий 8: Guardrails (B5)

```bash
# Посмотреть guardrails эксперимента 1
curl -s -H "X-API-Key: " http://localhost/api/experiments/1/guardrails

# Посмотреть историю срабатываний
curl -s -H "X-API-Key: " http://localhost/api/experiments/1/guardrail-triggers

# Для демо guardrail trigger: запустить эксперимент 1, засылать много error-событий,
# подождать 30 секунд — guardrail checker обнаружит превышение и выполнит действие.
```

## Сценарий 9: Отчёт (B6)

```bash
# B6-1: Фильтр по периоду
curl -s -H "X-API-Key: " \
  "http://localhost/api/experiments/1/report?start=2025-01-01T00:00:00&end=2026-12-31T00:00:00"

# B6-2: Разрез по вариантам — результат содержит variants[] с отдельными метриками

# B6-3: Метрики эксперимента — conversion_rate, error_rate, avg_latency

# B6-4, B6-5: Фиксация исхода — см. Сценарий 1, шаг 10
```

## Сценарий 10: Ограничение участия (B5-6)

```bash
# Посмотреть текущую политику
curl -s -H "X-API-Key: " http://localhost/api/participation-policy

# Изменить лимит
curl -s -X PUT -H "X-API-Key: " -H "Content-Type: application/json" \
  http://localhost/api/participation-policy \
  -d '{"max_concurrent_experiments": 2, "cooldown_seconds": 3600}'

# При превышении лимита decide вернёт reason: "participation_limit"
```

## Сценарий 11: Freeze после запуска (инвариант)

```bash
# Попытка редактировать запущенный эксперимент
curl -s -X PUT -H "X-API-Key: " -H "Content-Type: application/json" \
  http://localhost/api/experiments/2 \
  -d '{"name": "Changed Name"}'
# Expected: 409 — Cannot edit experiment in status 'running'
```

## Сценарий 12: Один активный эксперимент на флаг (инвариант)

```bash
# Создать второй эксперимент на show_recommendations (при работающем exp 2)
curl -s -X POST -H "X-API-Key: " -H "Content-Type: application/json" \
  http://localhost/api/experiments \
  -d '{"flag_key": "show_recommendations", "name": "Conflict test", "audience_pct": 50, "variants": [{"name": "A", "value": "x", "weight": 25, "is_control": true}, {"name": "B", "value": "y", "weight": 25}]}'
# Допустим, id = 5

curl -s -X POST -H "X-API-Key: " http://localhost/api/experiments/5/submit-review
curl -s -X POST -H "X-API-Key: " -H "Content-Type: application/json" \
  http://localhost/api/experiments/5/approve -d '{"comment": "ok"}'
curl -s -X POST -H "X-API-Key: " http://localhost/api/experiments/5/start
# Expected: 409 — Another experiment is already running/paused
```

---

## Part C: Сценарии допфич

## Сценарий 13: Конфликтные домены — Mutual Exclusion (Part C.1)

```bash
# 1. Создать домен
curl -s -X POST -H "X-API-Key: " -H "Content-Type: application/json" \
  http://localhost/api/conflict-domains \
  -d '{"key":"checkout","name":"Checkout Flow","description":"Experiments affecting checkout page"}'

# 2. Создать два флага и два эксперимента
curl -s -X POST -H "X-API-Key: " -H "Content-Type: application/json" \
  http://localhost/api/flags \
  -d '{"key": "checkout_btn", "flag_type": "string", "default_value": "grey"}'

curl -s -X POST -H "X-API-Key: " -H "Content-Type: application/json" \
  http://localhost/api/flags \
  -d '{"key": "checkout_banner", "flag_type": "string", "default_value": "none"}'

curl -s -X POST -H "X-API-Key: " -H "Content-Type: application/json" \
  http://localhost/api/experiments \
  -d '{"flag_key":"checkout_btn","name":"Button Color A","audience_pct":100,"variants":[{"name":"ctrl","value":"grey","weight":50,"is_control":true},{"name":"treat","value":"blue","weight":50}]}'
# → id = N1

curl -s -X POST -H "X-API-Key: " -H "Content-Type: application/json" \
  http://localhost/api/experiments \
  -d '{"flag_key":"checkout_banner","name":"Banner Style B","audience_pct":100,"variants":[{"name":"ctrl","value":"none","weight":50,"is_control":true},{"name":"treat","value":"promo","weight":50}]}'
# → id = N2

# 3. Назначить обоим один домен, разные приоритеты
curl -s -X PUT -H "X-API-Key: " -H "Content-Type: application/json" \
  http://localhost/api/experiments/N1/conflict-domains \
  -d '{"domain_keys":["checkout"],"priority":10}'

curl -s -X PUT -H "X-API-Key: " -H "Content-Type: application/json" \
  http://localhost/api/experiments/N2/conflict-domains \
  -d '{"domain_keys":["checkout"],"priority":1}'

# 4. Одобрить и запустить оба
# ... submit-review → approve → start для обоих

# 5. Decide — высокий приоритет побеждает
curl -s -X POST -H "Content-Type: application/json" \
  http://localhost/api/decide \
  -d '{"subject_id":"user-42","flags":["checkout_btn","checkout_banner"]}'
# Expected: checkout_btn → experiment variant (priority 10)
#           checkout_banner → default "none" (conflict_domain_lost, priority 1)

# 6. Проверить детали домена
curl -s -H "X-API-Key: " http://localhost/api/conflict-domains/checkout
# Expected: список привязанных экспериментов с приоритетами
```

## Сценарий 14: Конфликтные домены — Deterministic Tie-break (Part C.1)

```bash
# При равных приоритетах — SHA256 tie-break
curl -s -X PUT -H "X-API-Key: " -H "Content-Type: application/json" \
  http://localhost/api/experiments/N1/conflict-domains \
  -d '{"domain_keys":["checkout"],"priority":5}'

curl -s -X PUT -H "X-API-Key: " -H "Content-Type: application/json" \
  http://localhost/api/experiments/N2/conflict-domains \
  -d '{"domain_keys":["checkout"],"priority":5}'

# 3 вызова — один и тот же результат
for i in 1 2 3; do
  curl -s -X POST -H "Content-Type: application/json" \
    http://localhost/api/decide \
    -d '{"subject_id":"stable-user","flags":["checkout_btn","checkout_banner"]}'
  echo
done
# Expected: все 3 ответа идентичны — один флаг experiment, другой default
```

## Сценарий 15: Learnings Library — CRUD + Search (Part C.2)

```bash
# 1. Создать learning для эксперимента
curl -s -X POST -H "X-API-Key: " -H "Content-Type: application/json" \
  http://localhost/api/learnings \
  -d '{
    "experiment_id": 1,
    "hypothesis": "Changing button color to blue increases checkout CTR",
    "result_summary": "Blue +15% CTR vs green, statistically significant p<0.01",
    "outcome": "rollout",
    "primary_metric": "conversion_rate",
    "context_tags": ["checkout", "button", "ctr", "mobile"],
    "segment": "All mobile users, RU region",
    "notes": "Strong effect on mobile (+22%), neutral on desktop (+3% NS)"
  }'
# → id = 1

# 2. Обновить learning
curl -s -X PUT -H "X-API-Key: " -H "Content-Type: application/json" \
  http://localhost/api/learnings/1 \
  -d '{"notes": "Updated: effect persisted after 4 weeks of observation"}'

# 3. Поиск по тексту
curl -s -H "X-API-Key: " \
  "http://localhost/api/learnings?q=button+color"
# Expected: learning с hypothesis содержащим "button color"

# 4. Фильтр по outcome
curl -s -H "X-API-Key: " \
  "http://localhost/api/learnings?outcome=rollout"

# 5. Фильтр по тегу
curl -s -H "X-API-Key: " \
  "http://localhost/api/learnings?tag=checkout"

# 6. Посмотреть аудит
curl -s -H "X-API-Key: " http://localhost/api/learnings/1
# Expected: audit[] с записями create и update

# 7. Learning по эксперименту
curl -s -H "X-API-Key: " http://localhost/api/experiments/1/learning
```

## Сценарий 16: Learnings Library — Find Similar (Part C.2)

```bash
# Создать ещё learnings для других экспериментов
curl -s -X POST -H "X-API-Key: " -H "Content-Type: application/json" \
  http://localhost/api/learnings \
  -d '{
    "experiment_id": 2,
    "hypothesis": "Recommendation carousel increases revenue per visit",
    "result_summary": "No significant effect on revenue",
    "outcome": "no_effect",
    "primary_metric": "revenue",
    "context_tags": ["recommendations", "carousel", "revenue"]
  }'

# Найти похожие для learning 1
curl -s -H "X-API-Key: " http://localhost/api/learnings/1/similar
# Expected: список learnings отсортированных по score (совпадение flag_key × 3, tags × 2, metric × 2, outcome × 1)
```

## Сценарий 17: Уведомления — Настройка каналов (Part C.3)

```bash
# 1. Telegram канал
curl -s -X POST -H "X-API-Key: " -H "Content-Type: application/json" \
  http://localhost/api/notification-channels \
  -d '{"key":"team-tg","channel_type":"telegram","config":{"chat_id":"-100123456","bot_token":"123456:ABC-DEF"}}'

# 2. Slack канал
curl -s -X POST -H "X-API-Key: " -H "Content-Type: application/json" \
  http://localhost/api/notification-channels \
  -d '{"key":"team-slack","channel_type":"slack","config":{"webhook_url":"https://hooks.slack.com/xxx","channel":"#ab-testing"}}'

# 3. Webhook канал
curl -s -X POST -H "X-API-Key: " -H "Content-Type: application/json" \
  http://localhost/api/notification-channels \
  -d '{"key":"pagerduty","channel_type":"webhook","config":{"url":"https://events.pagerduty.com/xxx"}}'

# 4. Список каналов
curl -s -H "X-API-Key: " http://localhost/api/notification-channels
```

## Сценарий 18: Уведомления — Правила и отправка (Part C.3)

```bash
# 1. Правило на guardrail alerts → Telegram
curl -s -X POST -H "X-API-Key: " -H "Content-Type: application/json" \
  http://localhost/api/notification-rules \
  -d '{
    "name": "Guardrail Alerts",
    "event_trigger": "guardrail_triggered",
    "channel_key": "team-tg",
    "severity": "critical",
    "rate_limit_seconds": 300
  }'

# 2. Правило на все lifecycle events → Slack
curl -s -X POST -H "X-API-Key: " -H "Content-Type: application/json" \
  http://localhost/api/notification-rules \
  -d '{
    "name": "Lifecycle Updates",
    "event_trigger": "*",
    "channel_key": "team-slack",
    "severity": "info"
  }'

# 3. Тестовое уведомление
curl -s -X POST -H "X-API-Key: " -H "Content-Type: application/json" \
  http://localhost/api/notifications/test \
  -d '{"channel_key": "team-tg", "message": "Test notification from LOTTY"}'
# Expected: 200, notification sent + logged

# 4. Запустить эксперимент → проверить лог
# (lifecycle transition triggers notification)

# 5. Лог уведомлений
curl -s -H "X-API-Key: " http://localhost/api/notification-log
# Expected: записи со статусами sent/rate_limited/deduplicated

# 6. Фильтрация лога
curl -s -H "X-API-Key: " \
  "http://localhost/api/notification-log?channel=team-tg&status=sent&limit=5"
```
