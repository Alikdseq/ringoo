# Pre-commit аудит релизного дерева Ringoo

**Дата:** 2026-12-30
**Worktree:** `C:\ringoo-wt-release-final`
**Ветка:** `release/final-preproduction-2026-12`
**HEAD:** `00978b2262a108d363dc5c466133134085241afb`

Commit, `git add`, push, merge и deploy не выполнялись. Файлы не удалялись. Исходные worktree не изменялись. Значения секретов в этот отчёт не включены.

## 1. Состояние Git

| Проверка | Результат |
|---|---|
| `git branch --show-current` | `release/final-preproduction-2026-12` |
| Изменённые tracked-файлы | 45 |
| `git diff --stat` | 45 files, +1491 / −606 |
| `git diff --check` | exit 0; только предупреждения CRLF, без whitespace-ошибок |
| Untracked (`git ls-files --others --exclude-standard`) | 63 пути: 46 файлов `backend/media/`, 1 отчёт импорта 1С, 16 файлов релиза |

Новые файлы релиза не входят в `git diff --stat`. Их содержимое просмотрено отдельно.

## 2. Конфигурация и секреты

Просмотрен diff:

- `.env.example`
- `.env.production.example`
- `backend/.env.example`
- `docker-compose.yml`
- `docker-compose.prod.yml`
- `backend/config/settings/base.py`
- `backend/config/settings/production.py`
- `backend/config/settings/test.py`
- `backend/config/settings/test_postgres.py`

Результаты:

- Diff example-файлов и compose добавляет только параметры чека ЮKassa. Налоговые коды и предмет расчёта пустые. `YOOKASSA_RECEIPT_MEASURE=piece`.
- `YOOKASSA_SECRET_KEY` в example-файлах пустой.
- Новых секретов в diff нет.
- В текущих example-файлах уже на HEAD есть placeholders и локальный dev-default для `DB_PASSWORD`. Этот аудит их не менял и значения не печатает.
- `production.py` по-прежнему запрещает `DEBUG=True`. Diff только предупреждает, если чеки включены, а коды НДС или предмет расчёта пустые.
- `BONUS_ENABLED` в `base.py` остаётся выключенным, пока env не равен `1/true/yes`. В `test.py` явно `False`. Логика списания бонусов в payment/order diff не менялась. Первый чек отклоняет заказ с ненулевым `bonus_used`.
- Тестовый режим ЮKassa разделён: production проверяет префикс `test_` относительно `YOOKASSA_TEST_MODE`. `test.py` держит оплату выключенной и пустые shop/secret. Тестовые фикстуры `vat_code=1` и `commodity` заданы только в `test.py`.
- В изменённых конфиг-файлах нет `55432`, `ringoo_pg_concurrency_test` и локальных путей worktree.
- Реальные `.env` / `.env.production` / `backend/.env` в дереве отсутствуют и игнорируются Git.

## 3. Миграции

| Миграция | Зависимость | Соответствие модели | Обратимость |
|---|---|---|---|
| `orders.0017_order_number_counter` | `orders.0016_onec_operation_user_set_null` | `OrderNumberCounter`: unique `date`, `last_value`, таблица `orders_ordernumbercounter` | `CreateModel`, стандартный reverse |
| `payments.0006_payment_receipt_snapshot` | `payments.0005_block10_state_sync` | `Payment.receipt_snapshot`, `Payment.receipt_registration` | `AddField`, reverse удаляет поля |
| `payments.0007_settlement_receipt` | `payments.0006` и `orders.0016` | `Payment.yookassa_receipt_id`; `SettlementReceipt` OneToOne на order и payment; unique `idempotence_key`; unique непустой `yookassa_receipt_id`; индекс `(status, next_attempt_at)` | reverse снимает constraint, index, model и поле |
| `stores.0014_alter_store_is_warehouse_alter_store_working_hours` | `stores.0013_manager_slug_allow_unicode` | `help_text` / `verbose_name` совпадают с `stores.models.Store` | `AlterField`; ранее на изолированной БД sqlmigrate был no-op |

Последовательность корректна: после `0016` / `0005` / `0013` нет параллельных веток. Миграции в этом аудите не изменялись.

## 4. Платежи и фискализация

Просмотрены diff `backend/apps/payments/`, `backend/apps/orders/`, `backend/integrations/onec/`, `backend/integrations/yookassa/`, `backend/tests/test_concurrency_postgres.py`, новые модули и тесты.

Подтверждено по коду:

- Первый чек собирается с `payment_mode=full_prepayment`. Другой режим отклоняется. Пустые VAT/subject блокируют оплату; `commodity` автоматически не подставляется.
- Снимок первого чека сохраняется в `Payment.receipt_snapshot`. Повтор с тем же ключом не меняет состав.
- Второй чек создаётся только при `closed + completed` для оплаченного онлайн-заказа. Вызовы стоят в переходе статуса и во входящем событии 1С. `processing`, `ready` и `closed + cancelled` операцию не создают. `ensure_settlement_receipt_operation` сам проверяет статус, `closure_result`, тип оплаты и paid-платёж.
- Отмена не вызывает создание второго чека: cancel уходит в `cancel_order_and_release_stock` до блока выдачи.
- Повтор того же или нового `event_id` возвращает существующую `SettlementReceipt` по OneToOne. Unique `order`, `payment` и `idempotence_key` не дают второй строки.
- Второй чек — `POST /v3/receipts` с `full_payment` и `settlements.type=prepayment`. Новый платёж не создаётся. Тесты проверяют, что число платежей остаётся 1.
- Неоднозначный ответ: сначала `GET/list` существующих чеков, затем тот же Idempotence-Key. Статус `ambiguous` повторный POST не делает. Несколько удалённых чеков зачёта переводят операцию в `ambiguous`.
- Уже paid-платёж при повторной сверке обновляет только статус регистрации чека и не создаёт повторную оплату / повторную отправку в 1С.
- PostgreSQL-тесты второго чека: один чек при двух параллельных `closed+completed`; параллельный ambiguous retry сверяет существующий чек без нового ключа и без нового POST.

## 5. Frontend и NPM

- `next`, `@next/bundle-analyzer`, `eslint-config-next` зафиксированы на `16.5.3`.
- `react` / `react-dom` остаются `19.2.3`.
- `package-lock.json` корневой блок совпадает с `package.json`. Разрешённые версии: `next@16.5.3`, `axios@1.23.0`, `@sentry/nextjs@10.78.3`, `eslint@9.39.5`.
- Зафиксированные overrides из `package.json` уже разрешены в lock-файле (`cross-spawn@7.1.2`, `vite@8.3.8`, `terser@5.51.4` и остальные). `npm ci --dry-run --ignore-scripts` завершился с кодом 0 и lock-файл не изменил.
- Checkout требует email для онлайн-оплаты и показывает ошибки через `getFriendlyErrorMessage`.
- Страница заказа передаёт тип оплаты и исход закрытия в `paymentStatusLabel`. Для выданного cash/card-заказа показывается «Оплачено при получении».
- `node_modules` и `.next` присутствуют локально, игнорируются Git и в commit не входят.

## 6. Содержимое `docs/reports/`

На момент начала аудита:

| Файл | Назначение |
|---|---|
| `FINAL_RELEASE_READINESS_REPORT.md` | Итог готовности именно релизного дерева `C:\ringoo-wt-release-final` |
| `POSTGRESQL_CONCURRENCY_TEST_REPORT.md` | Протокол первого изолированного PostgreSQL-прогона |

Других файлов в каталоге не было. Этот pre-commit отчёт добавлен после проверки.

## 7. Список А. Рекомендуется включить в коммит

### Изменённые tracked-файлы (45)

- `.env.example`
- `.env.production.example`
- `backend/.env.example`
- `backend/apps/bonus/tests.py`
- `backend/apps/content/tests.py`
- `backend/apps/orders/admin.py`
- `backend/apps/orders/models.py`
- `backend/apps/orders/serializers.py`
- `backend/apps/orders/services/transitions.py`
- `backend/apps/payments/admin.py`
- `backend/apps/payments/locks.py`
- `backend/apps/payments/models.py`
- `backend/apps/payments/services.py`
- `backend/apps/payments/tasks.py`
- `backend/apps/payments/views.py`
- `backend/apps/payments/yookassa_service.py`
- `backend/apps/products/sync_models.py`
- `backend/apps/promotions/tests.py`
- `backend/apps/stores/tests.py`
- `backend/config/settings/base.py`
- `backend/config/settings/production.py`
- `backend/config/settings/test.py`
- `backend/config/settings/test_postgres.py`
- `backend/integrations/onec/inbound.py`
- `backend/integrations/tests_email_service.py`
- `backend/integrations/yookassa/client.py`
- `backend/tests/test_concurrency_postgres.py`
- `backend/tests/test_onec_contract_v2.py`
- `backend/tests/test_payment_dual_pricing.py`
- `backend/tests/test_payment_security.py`
- `backend/tests/test_yookassa_payments.py`
- `docker-compose.prod.yml`
- `docker-compose.yml`
- `docs/ONEC_INCOMING_ORDER_STATUS_API.md`
- `docs/PRODUCTION_DEPLOY.md`
- `docs/integrations/1c-api-contract.md`
- `docs/ops/ROLLBACK_PROCEDURE.md`
- `docs/payments/YOOKASSA_INTEGRATION.md`
- `frontend/package-lock.json`
- `frontend/package.json`
- `frontend/src/app/checkout/page.tsx`
- `frontend/src/app/order-status/OrderStatusContent.tsx`
- `frontend/src/app/orders/[id]/page.tsx`
- `frontend/src/app/orders/page.test.tsx`
- `frontend/src/lib/orders/status-labels.ts`

### Новые файлы релиза

- `backend/apps/orders/migrations/0017_order_number_counter.py`
- `backend/apps/payments/migrations/0006_payment_receipt_snapshot.py`
- `backend/apps/payments/migrations/0007_settlement_receipt.py`
- `backend/apps/payments/settlement.py`
- `backend/apps/payments/yookassa_receipt.py`
- `backend/apps/stores/migrations/0014_alter_store_is_warehouse_alter_store_working_hours.py`
- `backend/tests/test_order_number_format.py`
- `backend/tests/test_order_number_postgres.py`
- `backend/tests/test_settlement_receipt_postgres.py`
- `backend/tests/test_yookassa_receipts.py`
- `backend/tests/test_yookassa_settlement_receipts.py`
- `docs/security/NPM_AUDIT_DECEMBER_2026.md`
- `docs/reports/FINAL_RELEASE_READINESS_REPORT.md`
- `docs/reports/PRE_COMMIT_AUDIT_REPORT.md`
- `frontend/src/lib/orders/status-labels.test.ts`

Итого без списка В: 45 изменённых + 15 новых = 60 файлов.

## 8. Список Б. Исключить из коммита, не удалять

- `backend/media/` — 46 пользовательских/тестовых загрузок: фото менеджеров, галерея, товары, магазины, видеоотзывы.
- `backend/onec_import_report_apply.json` — локальный отчёт неудачного apply импорта каталога 1С, к релизу не относится.
- `frontend/node_modules/` — зависимости, игнорируются Git.
- `frontend/.next/` — локальная сборка, игнорируется Git.
- `backend/**/__pycache__/` и `*.pyc` — кэш Python, игнорируется Git.

Логов, дампов БД, локальных sqlite-файлов и `.env` в untracked-списке нет.

## 9. Список В. Нужно решение владельца

### `docs/deployment/OPT_RINGO_RELEASE_CHECKLIST.md`

Чеклист относится к релизу, и на него ссылается diff `docs/PRODUCTION_DEPLOY.md`. Перед коммитом он расходится с фактическим состоянием релизного дерева:

- указан worktree `security/npm-audit-remediation`, а не `release/final-preproduction-2026-12`;
- написано, что PostgreSQL concurrency-тесты локально не запускались;
- полный backend указан как 1759 тестов, тогда как итоговый прогон релизного дерева — 1761 OK;
- в ожидаемых миграциях нет `stores.0014`.

Варианты: включить как есть, обновить перед коммитом или не включать.

### `docs/reports/POSTGRESQL_CONCURRENCY_TEST_REPORT.md`

Отчёт входит в запрошенный набор релизных отчётов, но описывает первый прогон в `C:\ringoo-wt-npm-audit` / `security/npm-audit-remediation`. В нём всё ещё сказано, что отдельного PostgreSQL concurrency-теста второго чека нет. В релизном дереве такие тесты уже есть: `backend/tests/test_settlement_receipt_postgres.py`, а повторный прогон 40 OK зафиксирован в `FINAL_RELEASE_READINESS_REPORT.md`.

Варианты: включить как исторический протокол первого прогона, обновить под релизное дерево или не включать.

Если оба файла из списка В будут включены без правок, коммит составит 62 файла.

## 10. Замечания

1. `git diff --check` чистый по ошибкам; предупреждения CRLF на Windows не блокируют коммит.
2. `.gitignore` закрывает `/media`, но не `backend/media/`. Поэтому загрузки видны как untracked. Их нужно явно не добавлять.
3. В `frontend/package-lock.json` нет отдельного ключа `overrides`, хотя версии override уже разрешены. `npm ci --dry-run` прошёл.
4. Example-файлы содержат ранее существовавшие placeholders. Текущий diff секретов не добавляет.
5. Онлайн-оплата в production examples остаётся выключенной пустыми налоговыми кодами. Это ожидаемый блокер до решения бухгалтера, не дефект коммита.
6. Код и тесты фискализации соответствуют правилам первого/второго чека. Бухгалтерские коды в git по-прежнему не записаны.
7. Этот аудит не повторял полный test suite: он проверял состав коммита и содержимое diff. Результаты прогонов взяты из уже записанного `FINAL_RELEASE_READINESS_REPORT.md`.

## 11. Итог

Релизное дерево готово к решению о коммите после выбора по двум устаревшим документам из списка В. Артефакты из списка Б в коммит не входят. Секреты в изменениях не обнаружены. Миграции согласованы с моделями. `git add`, commit и push не выполнялись.
