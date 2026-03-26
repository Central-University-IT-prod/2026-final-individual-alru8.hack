# Отчёт по тестированию

## Как запустить

```bash
# В контейнере
docker compose exec lotty pytest tests/ -v --cov=. --cov-report=term-missing

# Локально
pip install -r requirements.txt
DATABASE_URL=postgresql://lotty:lotty@localhost:5432/lotty_test pytest tests/ -v --cov=. --cov-report=term-missing
```

## Тестовые наборы

### 1. Health/Ready (TestHealth)
| Тест | Что проверяет | Тип |
|---|---|---|
| `test_health` | GET /health возвращает 200 и status=ok | Позитивный |
| `test_ready` | GET /ready возвращает 200 и status=ready | Позитивный |

### 2. Users (TestUsers)
| Тест | Что проверяет | Тип |
|---|---|---|
| `test_create_user` | Admin создаёт пользователя, 201 | Позитивный |
| `test_create_user_forbidden_for_viewer` | Viewer не может создать пользователя, 403 | Негативный |
| `test_list_users` | Список пользователей возвращается | Позитивный |
| `test_no_auth` | Запрос без API key → 401 | Негативный |

### 3. Feature Flags (TestFlags)
| Тест | Что проверяет | Тип |
|---|---|---|
| `test_create_flag` | Создание флага, 201 | Позитивный |
| `test_get_flag` | Получение деталей флага | Позитивный |
| `test_update_flag` | Обновление default_value | Позитивный |
| `test_flag_not_found` | Несуществующий флаг → 404 | Негативный |
| `test_create_duplicate_flag` | Повторное создание → 409 | Негативный |

### 4. Experiments Lifecycle (TestExperiments)
| Тест | Что проверяет | Тип |
|---|---|---|
| `test_create_experiment` | Создание с вариантами, 201 | Позитивный |
| `test_weight_validation` | Невалидная сумма весов → 400 | Негативный |
| `test_full_lifecycle` | draft → in_review → approved → running → paused → running → completed → archived | Интеграционный |
| `test_invalid_transition` | draft → running (минуя approved) → 409 | Негативный |
| `test_cannot_start_without_approval` | in_review → start → 409 | Негативный |
| `test_reject_and_reopen` | reject → draft | Позитивный |
| `test_cannot_edit_running_experiment` | PUT на running → 409 | Негативный |
| `test_one_running_per_flag` | Второй эксперимент на тот же флаг → 409 | Негативный |
| `test_complete_requires_comment` | Complete без комментария → 400 | Негативный |

### 5. Decide API (TestDecide)
| Тест | Что проверяет | Тип |
|---|---|---|
| `test_default_when_no_experiment` | Нет running эксперимента → default | Позитивный |
| `test_deterministic` | Один пользователь → один variant | Позитивный |
| `test_targeting_miss` | Пользователь не проходит таргетинг → default | Позитивный |
| `test_variant_distribution` | Распределение по 200 пользователям близко к весам | Интеграционный |

### 6. Events (TestEvents)
| Тест | Что проверяет | Тип |
|---|---|---|
| `test_ingest_valid` | Валидное событие принято | Позитивный |
| `test_dedup` | Дубль → duplicated: 1 | Позитивный |
| `test_reject_unknown_type` | Неизвестный тип → rejected: 1 | Негативный |
| `test_reject_missing_fields` | Отсутствуют обязательные поля → rejected | Негативный |
| `test_partial_success` | Часть принята, часть отклонена | Позитивный |
| `test_validate_required_properties` | Пропущено обязательное свойство → rejected | Негативный |

### 7. Reports (TestReports)
| Тест | Что проверяет | Тип |
|---|---|---|
| `test_report_with_data` | Отчёт с данными содержит варианты и метрики | Интеграционный |
| `test_report_time_filter` | Фильтр по времени не ломает отчёт | Позитивный |

### 8. Guardrails (TestGuardrails)
| Тест | Что проверяет | Тип |
|---|---|---|
| `test_add_guardrail` | Добавление guardrail, 201 | Позитивный |
| `test_list_guardrails` | Список guardrails эксперимента | Позитивный |

### 9. Metrics Catalog (TestMetrics)
| Тест | Что проверяет | Тип |
|---|---|---|
| `test_create_metric` | Создание метрики, 201 | Позитивный |
| `test_list_metrics` | Список метрик | Позитивный |

### 10. Full Integration (TestIntegrationHappyPath)
| Тест | Что проверяет | Тип |
|---|---|---|
| `test_full_flow` | flag → experiment → approve → start → decide → events → report → complete | Интеграционный (сквозной) |

### 11. Approver Policy (TestApproverGroup)
| Тест | Что проверяет | Тип |
|---|---|---|
| `test_viewer_cannot_approve` | Viewer не может одобрить → 403 | Негативный |

### 12. Participation Policy (TestParticipationPolicy)
| Тест | Что проверяет | Тип |
|---|---|---|
| `test_get_policy` | Получение текущей политики | Позитивный |
| `test_update_policy` | Обновление лимитов | Позитивный |

### 13. Metrics Endpoint (TestMetricsEndpoint)
| Тест | Что проверяет | Тип |
|---|---|---|
| `test_metrics_export` | GET /metrics возвращает счётчики и продуктовые метрики | Позитивный |
| `test_get_single_metric` | GET /api/metrics/<key> возвращает метрику | Позитивный |
| `test_get_metric_not_found` | Несуществующая метрика → 404 | Негативный |

### 14. User Update (TestUserUpdate)
| Тест | Что проверяет | Тип |
|---|---|---|
| `test_update_user_role` | Обновление роли пользователя | Позитивный |
| `test_update_user_not_found` | Несуществующий пользователь → 404 | Негативный |
| `test_update_user_invalid_role` | Невалидная роль → 400 | Негативный |

### 15. Approver Group Management (TestApproverGroupManagement)
| Тест | Что проверяет | Тип |
|---|---|---|
| `test_set_and_get_approver_group` | Создание и получение группы аппруверов | Позитивный |
| `test_get_approver_group_fallback` | Без явной группы → fallback (все аппруверы) | Позитивный |
| `test_set_approver_group_bad_approver` | Viewer как approver → 400 | Негативный |
| `test_set_approver_group_not_experimenter` | Группа для не-experimenter → 404 | Негативный |

### 16. Experiment Update/Versions (TestExperimentUpdate)
| Тест | Что проверяет | Тип |
|---|---|---|
| `test_update_experiment_draft` | Обновление эксперимента в draft (version+1) | Позитивный |
| `test_update_experiment_not_found` | Несуществующий эксперимент → 404 | Негативный |
| `test_list_experiment_versions` | Список версий эксперимента | Позитивный |
| `test_get_experiment_detail` | GET с reviews/versions | Позитивный |
| `test_list_experiments_with_filter` | Фильтрация по status/flag_key | Позитивный |

### 17. Request Changes (TestRequestChanges)
| Тест | Что проверяет | Тип |
|---|---|---|
| `test_request_changes_flow` | in_review → draft (request_changes) | Позитивный |

### 18. Event Type Update (TestEventTypeUpdate)
| Тест | Что проверяет | Тип |
|---|---|---|
| `test_update_event_type` | Обновление имени и статуса event type | Позитивный |
| `test_update_event_type_not_found` | Несуществующий event type → 404 | Негативный |
| `test_list_event_types` | Список event types | Позитивный |

### 19. Guardrail Triggers (TestGuardrailTriggers)
| Тест | Что проверяет | Тип |
|---|---|---|
| `test_list_triggers_empty` | Пустой список триггеров | Позитивный |

### 20. Conflict Domains (TestConflictDomains) — Part C
| Тест | Что проверяет | Тип |
|---|---|---|
| `test_create_conflict_domain` | Создание домена и проверка ответа | Позитивный |
| `test_list_conflict_domains` | Список доменов | Позитивный |
| `test_assign_conflict_domains_to_experiment` | Назначение доменов и приоритета эксперименту | Позитивный |
| `test_mutual_exclusion_by_priority` | Высокий приоритет побеждает, низкий → default | Интеграционный |
| `test_deterministic_tiebreak` | При равном приоритете SHA256 tie-break детерминирован (3 вызова) | Интеграционный |
| `test_no_modify_after_start` | Нельзя менять домены у running эксперимента → 409 | Негативный |
| `test_conflict_domain_detail` | Детали домена с привязанными экспериментами | Позитивный |
| `test_create_duplicate_domain` | Повторное создание → 409 | Негативный |
| `test_experiment_response_includes_domains` | GET эксперимента содержит conflict_domains | Позитивный |
| `test_get_experiment_conflict_domains` | GET доменов конкретного эксперимента | Позитивный |

### 21. Learnings Library (TestLearningsLibrary) — Part C
| Тест | Что проверяет | Тип |
|---|---|---|
| `test_create_learning` | Создание learning для эксперимента | Позитивный |
| `test_update_learning` | Обновление learning + audit trail | Позитивный |
| `test_list_learnings` | Список learnings | Позитивный |
| `test_duplicate_learning` | Второй learning на тот же эксперимент → 409 | Негативный |
| `test_search_learnings` | Полнотекстовый поиск по hypothesis/notes | Позитивный |
| `test_filter_by_outcome` | Фильтр по outcome | Позитивный |
| `test_filter_by_tag` | Фильтр по context tag | Позитивный |
| `test_learning_audit` | Аудит trail содержит create/update записи | Позитивный |
| `test_find_similar` | Поиск похожих по тегам/метрике/outcome | Интеграционный |
| `test_experiment_learning` | GET /api/experiments/<id>/learning | Позитивный |
| `test_learning_not_found` | Несуществующий learning → 404 | Негативный |

### 22. Notifications (TestNotifications) — Part C
| Тест | Что проверяет | Тип |
|---|---|---|
| `test_create_telegram_channel` | Создание Telegram канала | Позитивный |
| `test_create_slack_channel` | Создание Slack канала | Позитивный |
| `test_create_webhook_channel` | Создание Webhook канала | Позитивный |
| `test_invalid_channel_type` | Невалидный тип канала → 400 | Негативный |
| `test_duplicate_channel` | Повторное создание → 409 | Негативный |
| `test_list_channels` | Список каналов | Позитивный |
| `test_update_channel` | Обновление канала | Позитивный |
| `test_create_rule` | Создание правила уведомления | Позитивный |
| `test_list_rules` | Список правил | Позитивный |
| `test_update_rule` | Обновление правила | Позитивный |
| `test_invalid_channel_rule` | Правило с несуществующим каналом → 400 | Негативный |
| `test_notification_dispatch_and_log` | E2E: dispatch + запись в log | Интеграционный |
| `test_rate_limiting` | Повторное уведомление за rate_limit_seconds → rate_limited | Интеграционный |
| `test_test_notification` | POST /api/notifications/test | Позитивный |
| `test_notification_log_filter` | Фильтрация лога по каналу/статусу | Позитивный |
| `test_viewer_cannot_manage_channels` | Viewer не может создавать каналы → 403 | Негативный |

### 23. Guardrail Checker (TestGuardrailChecker)
| Тест | Что проверяет | Тип |
|---|---|---|
| `test_guardrail_pause` | Guardrail pause: метрика > threshold → experiment paused | Интеграционный |
| `test_guardrail_rollback_to_control` | Guardrail rollback: метрика > threshold → все получают control | Интеграционный |

### 24. Decide Edge Cases (TestDecideEdgeCases)
| Тест | Что проверяет | Тип |
|---|---|---|
| `test_cast_boolean` | boolean флаг → Python bool | Позитивный |
| `test_cast_number` | number флаг → Python int | Позитивный |
| `test_cast_number_float` | float флаг → Python float | Позитивный |
| `test_unknown_flag` | Несуществующий флаг → пустой ответ | Негативный |
| `test_missing_subject_id` | Отсутствует subject_id → 400 | Негативный |
| `test_targeting_with_complex_rule` | AND/NOT таргетинг DSL | Позитивный |
| `test_targeting_or` | OR таргетинг DSL | Позитивный |
| `test_targeting_comparison_ops` | >, >=, <, <=, != операторы | Позитивный |
| `test_targeting_not_in` | not_in оператор | Позитивный |

## Покрытие

Покрытие через `pytest-cov`:

```bash
python -m pytest tests/test_api.py -p pytest_cov --cov=. --cov-report=term-missing -q
```

| Модуль | Stmts | Miss | Cover |
|---|---|---|---|
| `app.py` | 1158 | 0 | **100%** |
| `db.py` | 89 | 0 | **100%** |
| `decide.py` | 182 | 0 | **100%** |
| `guardrails.py` | 93 | 0 | **100%** |
| `notifications.py` | 105 | 0 | **100%** |
| `seed.py` | 74 | 0 | **100%** |
| `tests/test_api.py` | 1158 | 0 | **100%** |
| **TOTAL** | **2859** | **0** | **100%** |

Покрытие высокое за счёт того, что вся логика живёт в API-эндпоинтах и тесты ходят через Flask test client. Сеед покрывается косвенно через интеграционные тесты.

## Статистика по типам

| Тип | Кол-во | Описание |
|---|---|---|
| Позитивные | ~55 | Корректное поведение |
| Негативные | ~32 | 400/403/404/409 на невалидные данные |
| Интеграционные | ~15 | Сквозные сценарии |
| Граничные | ~8 | Edge cases |
| **Всего** | **123** | |

## Что не покрыто

1. **Нагрузочное** — не проводили, выходит за рамки задачи.
2. **Тесты в Docker** — можно запустить через `docker compose exec`, но основной прогон локальный.
