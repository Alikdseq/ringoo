# Отчёт: PostgreSQL concurrency-тесты Ringoo

Документ состоит из двух частей. Разделы 1–14 сохраняют исторический первый прогон и его исходные результаты. Раздел 15 фиксирует финальный повторный прогон в релизном дереве. Первоначальные числа первого прогона не заменялись.

**Актуальное релизное дерево:** `C:\ringoo-wt-release-final`
**Актуальная релизная ветка:** `release/final-preproduction-2026-12`

## Исторический первый прогон

**Дата:** 2026-12-30
**Worktree первого прогона:** `C:\ringoo-wt-npm-audit`
**Ветка первого прогона:** `security/npm-audit-remediation`
**HEAD:** `00978b2262a108d363dc5c466133134085241afb`

Production, production `DATABASE_URL`, production `.env` и существующие Docker volumes проекта не использовались и не изменялись. Commit, push, merge и deploy не выполнялись.

## 1. Версия PostgreSQL

```text
PostgreSQL 15.15 on x86_64-pc-linux-musl, compiled by gcc (Alpine 14.2.0) 14.2.0, 64-bit
```

Образ совпадает с проектом: `docker-compose.yml` использует `postgres:15-alpine`.

Подтверждение через Django:

- `connection.vendor == postgresql`
- host `127.0.0.1`
- port `55432`
- database `ringoo_test`

## 2. Способ запуска тестовой БД

Создан отдельный временный контейнер, не связанный с `ringoo_db` / `ringoo_postgres_data`:

| Параметр | Значение |
|---|---|
| Контейнер | `ringoo_pg_concurrency_test` |
| Образ | `postgres:15-alpine` |
| Публикация | `127.0.0.1:55432` → `5432` |
| Volume | `ringoo_pg_concurrency_test_data` |
| База | `ringoo_test` |
| Пользователь | `ringoo_test` |

Пароль хранится только локально вне репозитория и в отчёт не включён.

Существующие базы не удалялись:

- контейнер `ringoo_db` остался `exited`;
- volume `ringoo_postgres_data` не трогался;
- локальный Windows PostgreSQL 17 на порту `5432` не использовался.

Django для прогона создавал отдельную test database `ringoo_test_concurrency` и удалял её после завершения. После прогонов на изолированном инстансе остались только `postgres`, `ringoo_test`, `template0`, `template1`.

## 3. Изоляция

Тесты шли только против контейнера `ringoo_pg_concurrency_test` на `127.0.0.1:55432`.

Не использовались:

- production host / production database;
- `C:\ringoo` как рабочее дерево этой проверки;
- существующий compose volume Ringoo.

`C:\ringoo` остался на `main` / `00978b2262a108d363dc5c466133134085241afb`.

## 4. Аудит ранее пропущенных тестов

Полный SQLite suite: `Ran 1759 tests`, `skipped=40`.

Из этих 40:

- **38** требуют PostgreSQL;
- **2** к PostgreSQL не относятся и оставлены skipped.

Условия пропуска не ослаблялись и не удалялись.

Общие условия PostgreSQL-тестов:

1. `RINGOO_TEST_POSTGRES` ∈ `{1, true, yes}`;
2. `DJANGO_SETTINGS_MODULE=config.settings.test_postgres`;
3. `DATABASE_URL` указывает на PostgreSQL;
4. `connection.vendor == "postgresql"`.

`config.settings.test_postgres` включает реальные миграции. На SQLite `select_for_update` / `skip_locked` не доказывают конкурентную безопасность, поэтому эти тесты там пропускаются.

### 4.1. Список 38 PostgreSQL-тестов

| # | Тест | Что проверяет | Таблицы / блокировки |
|---|---|---|---|
| 1 | `tests.test_concurrency_postgres.PostgresPaymentConcurrencyTests.test_two_parallel_sync_yield_single_paid` | два параллельных sync Сбера дают один `paid` | `payments_payment`, unique paid-per-order |
| 2 | `...test_two_parallel_callbacks_idempotent` | два callback одного платежа | `payments_payment` |
| 3 | `...test_cancel_concurrent_with_bank_paid` | отмена vs оплата | `orders_order`, `payments_payment`, stock |
| 4 | `...PostgresYooKassaConcurrencyTests.test_two_parallel_yk_sync_single_paid` | два параллельных YooKassa sync | `payments_payment` |
| 5 | `...test_expire_concurrent_with_yk_paid` | expire vs YooKassa paid | order, payment, stock reserve |
| 6 | `...PostgresStockConcurrencyTests.test_last_non_serial_unit_single_winner` | два резерва последней несерийной единицы | `stores_stock` `select_for_update` |
| 7 | `...test_last_serial_unit_single_winner` | два резерва последней серийной единицы | `stores_stock` |
| 8 | `tests.test_stage5_concurrency_postgres.Stage5ConcurrencyPostgresTests.test_a_two_buyers_last_unit` | два покупателя, последняя единица | order create + pickup reserve |
| 9 | `...test_b_two_buyers_need_three_of_five` | два заказа по 3 из 5 | stock reserve |
| 10 | `...test_c_split_two_buyers_need_five` | split vatutina+tech-sklad | stock rows |
| 11 | `...test_d_cancel_then_parallel_reacquire` | после отмены два параллельных повторных захвата | reserve/release |
| 12 | `tests.test_stage5_vatutina_transfer.Stage5ConcurrentReserveTests.test_two_buyers_last_unit` | API: два покупателя, последняя единица | `/api/v1/orders/` |
| 13 | `tests.test_pickup_source_priority.PickupPriorityPostgresTests.test_store_rows_locked_before_stock` | порядок блокировок store → stock | `stores_store` `FOR NO KEY UPDATE`, `stores_stock` `FOR UPDATE` |
| 14 | `...test_crossing_queues_do_not_deadlock_or_oversell` | встречные очереди pickup без deadlock/oversell | store/stock locks |
| 15 | `...test_two_pickups_compete_for_last_warehouse_unit` | два pickup на последнюю складскую единицу | warehouse stock |
| 16 | `tests.test_onec_operations_postgres.OneCOperationsPostgresTests.test_two_workers_acquire_same_operation_once` | два worker одной операции 1С | `orders_onecoperation` skip_locked |
| 17 | `...test_skip_locked_does_not_wait_for_locked_operation` | skip_locked не ждёт чужой lock | OneCOperation |
| 18 | `...test_create_and_cancel_in_parallel_without_deadlock` | create+cancel без deadlock | Order → OneCOperation |
| 19 | `...test_fulfillment_arrives_while_cancel_request_is_in_flight` | выдача во время cancel request | order/operation |
| 20 | `...test_fulfillment_races_cancel_dispatch` | выдача vs dispatch отмены | order/operation |
| 21 | `...test_late_create_response_after_external_cancel` | поздний create после внешней отмены | inbound/operation |
| 22 | `...test_delete_user_with_operations` | удаление пользователя с операциями | user SET_NULL |
| 23 | `...test_parallel_repeat_cancel_requests` | повторные параллельные cancel | idempotency |
| 24 | `...test_breaker_counts_only_real_failures` | circuit breaker 1С | operations + cache |
| 25 | `tests.test_onec_stock_lifecycle_postgres.StockLifecyclePostgresTests.test_parallel_completion_of_orders_sharing_one_stock_row` | две выдачи одной stock row | stock lock |
| 26 | `...test_parallel_completion_of_the_same_order_deducts_once` | повторная выдача одного заказа | deduction once |
| 27 | `...test_parallel_cancel_of_completed_order_restocks_once` | параллельная отмена completed | restock once |
| 28 | `...test_reserve_waiting_for_snapshot_lands_on_onec_quantity` | резерв ждёт snapshot | row lock order |
| 29 | `...test_snapshot_waiting_for_reserve_keeps_it` | snapshot ждёт reserve | reserved_quantity |
| 30 | `...test_last_available_unit_with_existing_reserves` | последняя доступная единица при чужих резервах | available qty |
| 31 | `...test_snapshot_waiting_for_completion_subtracts_it` | snapshot после выдачи | quantity |
| 32 | `...test_completion_waiting_for_snapshot_deducts_from_new_value` | выдача после нового snapshot | quantity |
| 33 | `tests.test_r46_plan_store_concurrent_postgres.ConcurrentClaimPostgresTests.test_two_connections_only_one_claims` | два соединения, один claim плана 1С | `products_onec_catalog_import_plan` |
| 34 | `...test_reclaim_after_applied_fails` | повторный claim после apply | plan status |
| 35 | `tests.test_order_number_postgres.OrderNumberConcurrencyTests.test_parallel_creates_do_not_duplicate_numbers` | 8 параллельных созданий заказа | `orders_ordernumbercounter` `select_for_update` |
| 36 | `tests.test_order_product_rate.OrderProductRatePostgresLockTests.test_product_rate_with_nullable_product_join_succeeds` | `FOR UPDATE` + nullable JOIN | `orders_orderitem` |
| 37 | `...test_null_product_item_returns_400_not_500` | оценка позиции без product не даёт 500 | order item lock |
| 38 | `tests.test_order_product_rate.OrderProductRateTests.test_select_for_update_of_self_in_sql_when_supported` | SQL содержит `FOR UPDATE OF` | на SQLite skip: `select_for_update unsupported` |

### 4.2. Оставшиеся 2 skip из 40

| Тест | Причина |
|---|---|
| `apps.bonus.tests.TestBonusAPI` (`setUpClass`) | Bonus API URLs disabled (SEC-008) |
| `tests.test_onec_orders.OneCStubRetryTests.test_stub_does_not_recurse_on_retryable` | Real Celery installed — stub recursion N/A |

Эти skip не относятся к PostgreSQL и не снимались.

### 4.3. Сценарии из задания

| Сценарий | Где покрыт |
|---|---|
| Два одновременных резерва последней единицы | тесты 6, 7, 8, 12, 15, 30 |
| Одновременное изменение остатка | тесты 25–32 |
| Повторная обработка события / операции 1С | тесты 16, 20, 21, 23, 33, 34 |
| Одновременный одинаковый статус заказа | тесты 19, 26, 27 |
| Параллельное создание второго чека | отдельного PostgreSQL concurrency-теста нет; на SQLite есть последовательный `test_parallel_ensure_keeps_single_operation` и unique `order_id`/`payment_id` |
| Конкурентные worker/Celery-операции 1С | тесты 16–18 |
| Защита от двойного списания/резерва | тесты 1–7, 25–27 |
| `select_for_update` и unique constraints | тесты 13, 35–38 + schema check |
| Повтор после timeout / ambiguous | PostgreSQL-набор проверяет lock/idempotency; timeout второго чека покрыт SQLite settlement-тестами |

## 5. Миграции и схема

На `ringoo_test` выполнено `python manage.py migrate --noinput`. Все миграции применились, включая:

- `orders.0017_order_number_counter`
- `payments.0006_payment_receipt_snapshot`
- `payments.0007_settlement_receipt`

`python manage.py check` — без замечаний.

На PostgreSQL подтверждены:

- `payments_one_paid_per_order` — unique paid на заказ;
- `payments_settlement_receipt_order_id_key` / `payment_id_key`;
- `payments_settlement_receipt_idempotence_key_key`;
- `payments_settlement_receipt_yk_id_uniq`;
- `orders_ordernumbercounter_date_key`;
- `stores_stock_product_store_series_uniq`.

`makemigrations --check --dry-run --settings=config.settings.test` — `No changes detected`.

При `config.settings.test_postgres` тот же check предлагает уже существующий drift моделей (`products` rename index, `stores` alter field). Миграции ради этого не создавались: к concurrency-тестам это не относится, файлы миграций не менялись.

## 6. Первый прогон PostgreSQL-тестов

Команда: см. раздел 14.

Результат:

- найдено 38;
- выполнено 38;
- успешно 38;
- упало 0;
- skipped 0;
- время 262.848s;
- использовалась БД `ringoo_test_concurrency`.

## 7. Найденные проблемы

Подтверждённых race condition, deadlock, lost update или двойного создания операции в этих 38 тестах нет. Исправления приложения не потребовались.

Наблюдения, которые не являются падением concurrency-тестов:

1. `test_expire_concurrent_with_yk_paid` пишет `YooKassa HTTP 401 path=/receipts?...`. Тест при этом проходит: mock закрывает `get_payment`, а lookup первого чека может уйти в реальный HTTP без валидных ключей. Деньги и production не затрагивались.
2. Один промежуточный SQLite suite дал flake `tests.test_onec_stock_lifecycle.PhysicalReserveAvailableTests.test_sync_after_completion_does_not_restore_sold_unit` (`(8,2,6) != (9,2,7)`). Повтор того же теста и повтор полного suite прошли. К PostgreSQL-прогону это не относится.
3. Settlement receipt unique constraints есть, но отдельного PostgreSQL-теста двух потоков `ensure_settlement_receipt_operation` в проекте нет.

## 8. Исправления

Исправлений кода, тестов и миграций не вносилось. Добавлен только этот отчёт.

## 9. Повторный прогон

Повтор 38 PostgreSQL-тестов:

- `Ran 38 tests in 236.872s`
- `OK`
- skipped среди этих 38: 0

Целевые тесты оплат, чеков и 1С на SQLite:

- `Ran 159 tests`
- `OK`

Полный backend suite:

- `Ran 1759 tests in 54.814s`
- `OK (skipped=40)`

Django `check --settings=config.settings.test` — без замечаний.

## 10. Результаты по критериям

| Метрика | Значение |
|---|---|
| Ранее skipped всего | 40 |
| Из них PostgreSQL | 38 |
| Реально выполнено на PostgreSQL | 38 |
| Успешно | 38 |
| Упало | 0 |
| Осталось skipped среди PostgreSQL-набора | 0 |
| Полный suite после проверки | 1759 OK, skipped=40 |

В полном SQLite suite 40 skip сохраняются специально: 38 PostgreSQL-тестов нельзя считать доказанными на SQLite, плюс 2 несвязанных skip.

## 11. Остаточные риски

- Полный default suite по-прежнему не гоняет PostgreSQL-тесты, пока не заданы `RINGOO_TEST_POSTGRES` и test DB.
- Параллельное создание второго фискального чека на PostgreSQL отдельным concurrency-тестом не покрыто; защита сейчас — unique OneToOne и SQLite-тест последовательного повтора.
- Expire/YooKassa concurrency-тест может дергать HTTP receipts lookup.
- Бухгалтерские налоговые коды по-прежнему не подтверждены; к этой проверке не относятся.
- Временный контейнер `ringoo_pg_concurrency_test` оставлен запущенным для повторной проверки. Его можно остановить отдельно, не трогая `ringoo_postgres_data`.

## 12. Production

Production не затрагивался. Существующие базы не пересоздавались. Volumes Ringoo не очищались.

## 13. Готовность направления

Конкурентные сценарии резерва, оплаты, номеров заказов, операций 1С и складского lifecycle на PostgreSQL 15 прошли дважды. Для релиза этого направления блокеров по concurrency-тестам нет. Онлайн-оплата по-прежнему зависит от подтверждения налоговых параметров бухгалтером.

## 14. Команды для повторения

Пароль в команды ниже не подставлять в отчёт. Брать его из локального файла вне репозитория.

```powershell
# контейнер уже создан; при необходимости:
# docker start ringoo_pg_concurrency_test

cd C:\ringoo-wt-npm-audit\backend
$env:RINGOO_TEST_POSTGRES = "1"
$env:DJANGO_SETTINGS_MODULE = "config.settings.test_postgres"
$env:RINGOO_TEST_POSTGRES_NAME = "ringoo_test_concurrency"
$env:DATABASE_URL = "postgres://ringoo_test:<LOCAL_PASSWORD>@127.0.0.1:55432/ringoo_test"

python manage.py migrate --noinput
python manage.py check
python manage.py test `
  tests.test_concurrency_postgres `
  tests.test_stage5_concurrency_postgres `
  tests.test_r46_plan_store_concurrent_postgres `
  tests.test_onec_operations_postgres `
  tests.test_onec_stock_lifecycle_postgres `
  tests.test_order_number_postgres `
  tests.test_stage5_vatutina_transfer.Stage5ConcurrentReserveTests `
  tests.test_order_product_rate.OrderProductRatePostgresLockTests `
  tests.test_order_product_rate.OrderProductRateTests.test_select_for_update_of_self_in_sql_when_supported `
  tests.test_pickup_source_priority.PickupPriorityPostgresTests `
  --settings=config.settings.test_postgres --verbosity=2
```

Проверка версии:

```sql
SELECT version();
SELECT current_database();
```

Полный suite после PostgreSQL-прогона:

```powershell
Remove-Item Env:DATABASE_URL -ErrorAction SilentlyContinue
Remove-Item Env:RINGOO_TEST_POSTGRES -ErrorAction SilentlyContinue
python manage.py test --settings=config.settings.test --verbosity=1
```

## 15. Финальный повторный прогон в релизном дереве

Этот раздел не заменяет результаты разделов 1–14. Он фиксирует повторную проверку уже в релизном дереве. Исторические формулировки разделов 4.3, 7 и 11 о отсутствии отдельного PostgreSQL-теста второго чека относятся только к первому прогону.

**Дата:** 2026-12-30
**Релизное дерево:** `C:\ringoo-wt-release-final`
**Ветка:** `release/final-preproduction-2026-12`
**HEAD:** `00978b2262a108d363dc5c466133134085241afb`

Источник подтверждённых результатов: `docs/reports/FINAL_RELEASE_READINESS_REPORT.md` и фактические тесты релизного дерева. Production, production `DATABASE_URL`, production `.env` и volume `ringoo_postgres_data` не использовались.

### 15.1. Среда

Та же изолированная PostgreSQL 15.15, что и в первом прогоне:

| Параметр | Значение |
|---|---|
| Контейнер | `ringoo_pg_concurrency_test` |
| Адрес | `127.0.0.1:55432` |
| База | `ringoo_test` |
| Тестовая база Django | `ringoo_test_concurrency` |

### 15.2. Состав набора

В релизном дереве PostgreSQL concurrency suite содержит **40** тестов:

- прежние 38 тестов из раздела 4.1;
- `tests.test_settlement_receipt_postgres.SettlementReceiptPostgresConcurrencyTests.test_concurrent_closed_completed_creates_one_settlement_receipt`;
- `tests.test_settlement_receipt_postgres.SettlementReceiptPostgresConcurrencyTests.test_concurrent_ambiguous_retry_reconciles_without_new_key`.

На SQLite полный suite релизного дерева: `1761 tests, OK, skipped=42`. Из 42 skip 40 относятся к PostgreSQL, плюс бонусные API при выключенных URL и отдельный skip Celery stub.

### 15.3. Результаты прогонов

| Прогон | Результат |
|---|---|
| Concurrency suite №1 в релизном дереве | 40 tests, OK, 363.406s |
| Финальный повторный прогон | 40 tests, OK, 327.482s |
| Ошибки | 0 |
| Пропуски внутри PostgreSQL-набора | 0 |

Длительность финального повторного прогона: **327 секунд** (`327.482s`).

### 15.4. Конкурентное создание второго фискального чека

Отдельное покрытие есть в `backend/tests/test_settlement_receipt_postgres.py`. Оба теста прошли в составе двух полных PostgreSQL-прогонов релизного дерева.

1. `test_concurrent_closed_completed_creates_one_settlement_receipt`
   Оплаченный заказ с сохранённым первым чеком. Два потока одновременно отправляют `closed` + `completed` с разными `event_id`. Старт синхронизирован `threading.Barrier`. Пока первый mock-вызов создания чека удерживается, второй исполнитель видит уже созданную операцию. Итог: одна запись `SettlementReceipt`, один Idempotence-Key, один вызов создания чека, один платёж, заказ `closed` + `completed`. Повтор после завершения новый чек и новый ключ не создаёт.

2. `test_concurrent_ambiguous_retry_reconciles_without_new_key`
   После неоднозначного ответа два потока повторяют отправку. Используется `list_receipts`. Новый вызов создания чека не выполняется, ключ не меняется, статус становится `succeeded`.

Эти тесты не проверяют production-оплату и не создают реальные чеки ЮKassa. Отмена заказа, `processing` и `ready` покрыты отдельными SQLite-тестами `test_yookassa_settlement_receipts.py`, не этим PostgreSQL-файлом.

### 15.5. Внешний API ЮKassa

В логах обоих PostgreSQL-прогонов релизного дерева нет `YooKassa HTTP` и нет `Blocked external YooKassa HTTP`.

Утечка первого прогона в `test_expire_concurrent_with_yk_paid` закрыта: тест мокирует `list_receipts` / `get_receipt` и патчит клиент и в `yookassa_service`, и в `settlement`. В `config.settings.test` добавлен запрет `urlopen` на `api.yookassa.ru`. Settlement-тесты используют mock-клиент.

### 15.6. Миграция `stores.0014`

На изолированной БД подтверждено:

- `stores.0014_alter_store_is_warehouse_alter_store_working_hours` применена;
- повторное применение прошло без действий;
- выполнен откат к `stores.0013`;
- после отката миграция снова применена успешно.

`sqlmigrate` вперёд и назад показал `(no-op)`. Меняются только `verbose_name` и `help_text` полей `is_warehouse` и `working_hours`.

После исправления drift:

- `makemigrations --check --dry-run --settings=config.settings.test` → `No changes detected`
- `makemigrations --check --dry-run --settings=config.settings.test_postgres` → `No changes detected`

### 15.7. Что этот повтор не проверял

- реальную оплату ЮKassa на production;
- регистрацию первого и второго чека на production;
- полный `docker compose up` стека проекта;
- production gunicorn.

Эти проверки остаются предстоящими.

### 15.8. Команды финального повторного прогона

Пароль в команды ниже не подставлять. Брать его из локального файла вне репозитория.

```powershell
cd C:\ringoo-wt-release-final\backend
$env:RINGOO_TEST_POSTGRES = "1"
$env:DJANGO_SETTINGS_MODULE = "config.settings.test_postgres"
$env:RINGOO_TEST_POSTGRES_NAME = "ringoo_test_concurrency"
$env:DATABASE_URL = "postgres://ringoo_test:<LOCAL_PASSWORD>@127.0.0.1:55432/ringoo_test"

python manage.py migrate --noinput
python manage.py check
python manage.py test `
  tests.test_concurrency_postgres `
  tests.test_stage5_concurrency_postgres `
  tests.test_r46_plan_store_concurrent_postgres `
  tests.test_onec_operations_postgres `
  tests.test_onec_stock_lifecycle_postgres `
  tests.test_order_number_postgres `
  tests.test_settlement_receipt_postgres `
  tests.test_stage5_vatutina_transfer.Stage5ConcurrentReserveTests `
  tests.test_order_product_rate.OrderProductRatePostgresLockTests `
  tests.test_order_product_rate.OrderProductRateTests.test_select_for_update_of_self_in_sql_when_supported `
  tests.test_pickup_source_priority.PickupPriorityPostgresTests `
  --settings=config.settings.test_postgres --verbosity=2
```
