# Итоговый отчёт готовности релиза Ringoo

**Дата:** 2026-12-30
**Релизное дерево:** `C:\ringoo-wt-release-final`
**Ветка:** `release/final-preproduction-2026-12`
**База:** `00978b2262a108d363dc5c466133134085241afb` (`main`)

Commit, push, merge в `main`, deploy и команды на production не выполнялись. Секреты из `.env` / `.env.production` не читались и в отчёт не включены.

## 1. Релизное дерево

### Исходные worktree

| Путь | Ветка | HEAD | Незакоммиченное состояние на момент инвентаризации |
|---|---|---|---|
| `C:\ringoo` | `main` | `00978b2` | Платежи, фискализация, 1С, UI статусов; плюс локальные артефакты |
| `C:\ringoo-wt-nextjs-security` | `security/nextjs-december-2026` | `00978b2` | Только `frontend/package.json` и `package-lock.json` (Next.js 16.5.3) |
| `C:\ringoo-wt-npm-audit` | `security/npm-audit-remediation` | `00978b2` | Next.js 16.5.3, npm overrides, платежи, фискализация, 1С, тестовые исправления |

Все три ветки указывают на один и тот же commit. Содержимое сверено по diff и хешам файлов, не по именам веток. Отдельных commit на этих ветках нет: изменения существуют только в рабочих каталогах.

Других worktree Git не показал. Ветки `feature/onec-catalog-auto-sync` и `origin/fix/category-cache-ttl-60` в объединение не входили: они не содержат текущих незакоммиченных доработок релиза.

Исходные worktree после сборки не изменялись:

- `C:\ringoo` по-прежнему 58 строк `git status --short`;
- `backend/apps/payments/yookassa_service.py` в `C:\ringoo` сохранил хеш `772295D5…` и синтаксическую ошибку;
- `C:\ringoo-wt-npm-audit` по-прежнему 58 строк status, валидный `yookassa_service.py`;
- `C:\ringoo-wt-nextjs-security` по-прежнему только package-файлы.

### Соответствие функциональности

| Функциональность | Источник | Статус |
|---|---|---|
| NPM Security | `C:\ringoo-wt-npm-audit` `frontend/package.json`, lock, overrides | Перенесено в релизное дерево, не закоммичено |
| Next.js 16.5.3 | nextjs-worktree и npm-audit worktree | Перенесено; React/ReactDOM оставлены `19.2.3` |
| Платежи YooKassa | незакоммиченные файлы `C:\ringoo` и более полная версия `C:\ringoo-wt-npm-audit` | В релиз взята валидная версия npm-audit |
| Первый и второй чек | `yookassa_receipt.py`, `settlement.py`, migrations `0006`/`0007`, тесты | Перенесено |
| Интеграция 1С | `inbound.py`, `transitions.py`, docs | Перенесено |
| Независимые локальные правки `C:\ringoo` | whitespace в `frontend/src/app/admin/content/page.tsx`, `промпт.txt`, docx/pdf/rar, media | Сохранены в исходном дереве, в релиз не копировались |

Конфликтов merge/cherry-pick не было: релизное дерево создано от `00978b2`, затем в него скопированы проверенные файлы из npm-audit worktree после пофайлового сравнения с `C:\ringoo`.

### Что не переносилось

Временные файлы, `backend/media/`, `backend/onec_import_report_apply.json`, архивы витрины, локальные документы и секреты. После тестовых прогонов в релизном дереве снова появились untracked `backend/media/` и `backend/onec_import_report_apply.json`. В будущий commit они не входят.

## 2. NPM Security и Next.js

| Пакет | Версия |
|---|---|
| Next.js | `16.5.3` |
| React | `19.2.3` |
| React DOM | `19.2.3` |
| axios | `^1.23.0` |
| `@sentry/nextjs` | `^10.78.3` |
| eslint | `^9.39.5` |
| eslint-config-next | `16.5.3` |

Overrides: `cross-spawn 7.1.2`, `glob 14.0.9`, `minimatch@10 11.0.31`, `parse5 8.1.1`, `semver@6 6.3.2`, `semver@7 7.8.6`, `terser 5.51.4`, `vite 8.3.8`, `webpack-bundle-analyzer` → `ws 7.5.16`, `jsdom` → `ws 8.23.4`.

| Проверка | Результат |
|---|---|
| `npm ci` | успешно, 668 пакетов |
| `npm audit` | 0 vulnerabilities |
| `npm audit --omit=dev` | 0 vulnerabilities |
| `npx vitest run` | 72 files, 245 tests passed |
| `npm run type-check` | 0 ошибок |
| `npm run lint` | 0 errors, 133 warnings |
| `npm run build` | успешно, Next.js 16.5.3 |

Предупреждения ESLint существовали ранее и не исправлялись массовым рефакторингом. Во время `vitest` jsdom печатал сетевые ошибки AggregateError; набор при этом завершился с 245 passed.

## 3. Платежи и фискализация

В релизное дерево перенесены клиент ЮKassa, сервис оплаты, снимок первого чека, `SettlementReceipt`, Celery-задачи сверки, админка второго чека и обработка статусов 1С.

Первый чек собирается при создании платежа как `full_prepayment`. Успех оплаты подтверждается `GET /payments/{id}`: сумма, валюта, metadata и `payment_id`. Снимок хранится в `Payment.receipt_snapshot` и повторно не пересобирается из изменившегося заказа.

Второй чек создаётся только после `closed` + `completed`. Это верно и для самовывоза, и для доставки. `processing`, `ready` и `closed` + `cancelled` второй чек не создают. Второй чек — `POST /v3/receipts`, `payment_mode=full_payment`, `settlements.type=prepayment`. Новый платёж и повторное списание не создаются.

Идемпотентность:

- один `SettlementReceipt` на заказ и на платёж;
- уникальный `idempotence_key`;
- уникальный непустой `yookassa_receipt_id`;
- повтор использует сохранённый ключ и снимок;
- при timeout / неоднозначном ответе сначала `GET /receipts` и `GET /receipts/{id}`, новый ключ не выдаётся.

`yookassa_service.py`:

- в `C:\ringoo` файл синтаксически сломан около строки 534: фрагменты `sync_payment_from_yookassa` переставлены, `SyntaxError: unmatched ')'`;
- уникальных строк бизнес-логики, которых нет в npm-audit версии, в сломанном файле нет;
- в релиз взята синтаксически корректная версия из `C:\ringoo-wt-npm-audit`;
- дополнительно сверка первого чека теперь передаёт уже созданный клиент, а не исходный `client=None`. Иначе после успешной оплаты `remember_first_receipt_id` создавал новый HTTP-клиент.

### Новый PostgreSQL-тест второго чека

Файл: `backend/tests/test_settlement_receipt_postgres.py`.

1. `test_concurrent_closed_completed_creates_one_settlement_receipt`
   Оплаченный заказ с первым чеком. Два потока одновременно отправляют `closed` + `completed` с разными `event_id`. Старт синхронизирован `threading.Barrier`. Пока первый `POST /receipts` удерживается, второй исполнитель видит уже созданную операцию. Итог: одна запись второго чека, один Idempotence-Key, один вызов создания чека, один платёж, заказ `closed` + `completed`, повтор после завершения новый чек не создаёт.

2. `test_concurrent_ambiguous_retry_reconciles_without_new_key`
   После потерянного ответа два потока повторяют отправку. Используется `list_receipts`. Новый `POST /receipts` не выполняется, ключ не меняется.

Оба теста прошли в составе двух полных PostgreSQL-прогонов.

## 4. PostgreSQL

| Параметр | Значение |
|---|---|
| Версия | PostgreSQL 15.15, `postgres:15-alpine` |
| Контейнер | `ringoo_pg_concurrency_test` |
| Адрес | `127.0.0.1:55432` |
| База | `ringoo_test` / тестовая `ringoo_test_concurrency` |

Production БД и volume `ringoo_postgres_data` не использовались.

| Прогон | Результат |
|---|---|
| Concurrency suite №1 | 40 tests, OK, 363.406s |
| Concurrency suite №2 | 40 tests, OK, 327.482s |
| Ошибки | 0 |
| Пропуски внутри PostgreSQL-набора | 0 |

Ранее набор содержал 38 тестов. Добавлены 2 теста второго чека.

В логах обоих PostgreSQL-прогонов нет `YooKassa HTTP` и нет `Blocked external YooKassa HTTP`. Утечка `test_expire_concurrent_with_yk_paid` закрыта: тест мокирует `list_receipts` / `get_receipt`, патчит клиент и в `yookassa_service`, и в `settlement`. В `config.settings.test` добавлен запрет `urlopen` на `api.yookassa.ru`.

### Прежний migration drift

`makemigrations --check --dry-run --settings=config.settings.test` раньше отвечал `No changes detected`, потому что `MIGRATION_MODULES = DisableMigrations()` помечает приложения как unmigrated. Проверка не сравнивала модели с файлами миграций.

`config.settings.test_postgres` включает настоящие миграции, поэтому drift становился видимым. Причина не в драйвере PostgreSQL и не в `INSTALLED_APPS`.

Фактические расхождения:

1. `products.OneCCatalogImportPlan`: миграция `0010` создала индексы `products_on_status_exp_idx` и `products_on_created_desc_idx`, а модель задавала те же поля без явных имён. Django предлагал переименовать индексы. Исправлено возвратом явных имён в модель. Переименование в БД не выполнялось.
2. `stores.Store.is_warehouse` и `working_hours`: изменились только `verbose_name` и `help_text`. Тип, default и данные не менялись. Добавлена миграция `stores.0014_alter_store_is_warehouse_alter_store_working_hours`. `sqlmigrate` вперёд и назад показал `(no-op)`.

После исправления:

- `makemigrations --check --dry-run --settings=config.settings.test` → `No changes detected`
- `makemigrations --check --dry-run --settings=config.settings.test_postgres` → `No changes detected`

На изолированной БД `stores.0014` применена, повторно применена без действий, откатена к `0013` и снова применена.

Локальный прогон шёл на Django 5.1.15. Образ backend собрал Django 5.2.20, потому что `requirements.txt` задаёт диапазон `Django>=5.0,<6.0`. На результат `makemigrations` в проверенных режимах это не повлияло, но версии тестового интерпретатора и образа сейчас различаются.

## 5. Интеграция 1С

Правила сохранены и покрыты тестами `test_yookassa_settlement_receipts` и новым PostgreSQL-тестом:

| Статус 1С | Второй чек |
|---|---|
| `processing` | не создаётся |
| `ready` | не создаётся |
| `closed` + `completed` | создаётся один раз |
| `closed` + `cancelled` | не создаётся |

Повтор того же `event_id` и новый `event_id` после завершения не создают второй `SettlementReceipt`.

Целевой набор payment / receipt / 1С / номер заказа: **159 tests, OK**.

## 6. Налоговая конфигурация

Источники: официальные страницы ЮKassa

- https://yookassa.ru/developers/payment-acceptance/receipts/54fz/yoomoney/parameters-values
- https://yookassa.ru/developers/payment-acceptance/receipts/54fz/yoomoney/payments
- https://yookassa.ru/developers/payment-acceptance/receipts/54fz/other-services/parameters-values

Проверенные соответствия для «Чеки от ЮKassa»:

| Параметр | Официальное значение | Как задано в проекте |
|---|---|---|
| НДС 5% | `vat_code=7` | берётся из `YOOKASSA_RECEIPT_VAT_CODE` и `YOOKASSA_RECEIPT_SETTLEMENT_VAT_CODE` |
| Расчётный НДС 5/105 | `vat_code=9` | в коде не подставляется вместо ставки 5% |
| Первый чек | `payment_mode=full_prepayment` | зафиксировано в коде |
| Второй чек | `payment_mode=full_payment` | зафиксировано в коде |
| Зачёт предоплаты | `settlements.type=prepayment` | зафиксировано в коде |
| Немаркированный товар | `payment_subject=commodity` | только из настройки; пустое значение блокирует чек |
| Мера | `measure=piece` | default настройки |
| УСН доходы минус расходы | `tax_system_code=3` в справочнике сторонней кассы | для «Чеки от ЮKassa» параметр в справочнике не указан; поле необязательное |

Маркировка сейчас не подключена. Предметы `marked` / `non_marked` и их подакцизные варианты отклоняются. Фиктивные коды маркировки не формируются.

На сервере до включения онлайн-оплаты нужно задать, не выводя секреты:

- `YOOKASSA_SHOP_ID`
- `YOOKASSA_SECRET_KEY`
- `YOOKASSA_RECEIPT_VAT_CODE=7`
- `YOOKASSA_RECEIPT_SETTLEMENT_VAT_CODE=7`
- `YOOKASSA_RECEIPT_PAYMENT_SUBJECT=commodity`, если бухгалтер подтверждает немаркированный товар
- `YOOKASSA_RECEIPT_PAYMENT_MODE=full_prepayment` либо оставить пустым: код сам использует `full_prepayment`
- `YOOKASSA_RECEIPT_MEASURE=piece`
- `YOOKASSA_RECEIPT_TAX_SYSTEM_CODE` только если касса магазина этого требует

Пока VAT-коды и предмет расчёта пусты, онлайн-оплата и второй чек отклоняются. Это текущее безопасное состояние example-файлов.

Тестовые настройки используют учебные значения `vat_code=1` и `commodity`. Они не являются production-конфигурацией.

## 7. Git

Рабочая директория релизного дерева не закоммичена. `git diff --check` завершился с кодом 0. Есть только предупреждения Git о CRLF.

### Изменённые tracked-файлы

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

Tracked diff: 45 files, +1491 / −606.

### Новые файлы для будущего commit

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
- `docs/deployment/OPT_RINGO_RELEASE_CHECKLIST.md`
- `docs/reports/POSTGRESQL_CONCURRENCY_TEST_REPORT.md`
- `docs/reports/FINAL_RELEASE_READINESS_REPORT.md`
- `docs/security/NPM_AUDIT_DECEMBER_2026.md`
- `frontend/src/lib/orders/status-labels.test.ts`

### Миграции

- `backend/apps/orders/migrations/0017_order_number_counter.py`
- `backend/apps/payments/migrations/0006_payment_receipt_snapshot.py`
- `backend/apps/payments/migrations/0007_settlement_receipt.py`
- `backend/apps/stores/migrations/0014_alter_store_is_warehouse_alter_store_working_hours.py`

`.env`, `.env.production`, production-конфигурации, `node_modules` и секреты в список commit не входят. Example-файлы менялись только добавлением пустых параметров чека.

## 8. Полный прогон

| Набор | Результат |
|---|---|
| `manage.py check` | 0 issues |
| Полный backend suite, SQLite | 1761 tests, OK, skipped=42 |
| PostgreSQL concurrency, дважды | 40 OK + 40 OK |
| Frontend | 245 passed, type-check 0, lint 0 errors, build OK |
| npm audit | 0 / 0 |

`skipped=42` на SQLite: 40 PostgreSQL-зависимых тестов, бонусные API при выключенных URL и отдельный skip Celery stub. Новые 2 теста второго чека входят в эти 40.

## 9. Docker

Docker Desktop доступен локально.

| Проверка | Результат |
|---|---|
| Backend image `ringoo-backend:release-final-local` | сборка успешна |
| Frontend image, первая попытка | ошибка: контейнер не смог получить Geist с Google Fonts |
| Frontend image, повтор | успешно, Node `v20.20.2`, Next.js `16.5.3` |
| Frontend container | `GET /api/health` → 200 `{"status":"ok","service":"ringoo-frontend"}` |
| Backend image smoke | Django импортируется с `config.settings.test`, SQLite |
| `docker compose config --quiet` | успешно после временной подстановки example-файлов; временные копии удалены |

Полный `docker compose up` стека проекта не запускался, чтобы не трогать существующие volumes `ringoo_db` / `ringoo_postgres_data`. Production compose и production env не использовались. Production gunicorn не поднимался: для этого нужны серверные секреты.

## 10. Оставшиеся риски

1. **Онлайн-оплата на сервере сейчас должна оставаться выключенной.**
   Критичность: высокая для запуска оплаты, низкая для целостности кода.
   Причина: VAT-коды и предмет расчёта в example/production env пустые.
   Влияние: после deploy без заполнения настроек онлайн-оплата будет отклоняться.
   Действие: на сервере задать `7`, `7` и подтверждённый `commodity`; не использовать код `9` для ставки 5%.

2. **`requirements.txt` не фиксирует точную версию Django.**
   Критичность: средняя.
   Причина: диапазон `Django>=5.0,<6.0`. Локальные тесты шли на 5.1.15, свежий backend-образ поставил 5.2.20.
   Влияние: production может получить другую minor-версию, чем проверенный локальный suite.
   Действие: перед production-сборкой зафиксировать версию либо повторить suite внутри собранного образа.

3. **Основное дерево `C:\ringoo` всё ещё содержит синтаксически сломанный `yookassa_service.py`.**
   Критичность: высокая, если кто-то запустит или закоммитит именно это дерево.
   Причина: локальная порча файла сохранена намеренно, исходный worktree не перезаписывался.
   Влияние: релизное дерево от этого не зависит.
   Действие: коммитить только из `C:\ringoo-wt-release-final`.

4. **Первая Docker-сборка frontend зависит от доступности Google Fonts.**
   Критичность: средняя для воспроизводимой сборки.
   Причина: `next/font` скачивает Geist во время `npm run build`.
   Влияние: повторная сборка прошла; нестабильная сеть может снова сорвать image build.
   Действие: при следующей сборке проверить доступ к `fonts.googleapis.com` либо позже перевести шрифты на локальные файлы отдельной задачей.

5. **Налоговые коды не записаны в production env.**
   Критичность: высокая для фискализации, пока оплата включается.
   Причина: пустые значения оставлены как блокировка, а не заполнены автоматически.
   Влияние: безопасный отказ вместо неверного чека.
   Действие: заполнить серверные переменные после подтверждения бухгалтера. `tax_system_code=3` не включать, пока касса магазина этого не потребует.

6. **В релизном дереве после тестов есть untracked media и `onec_import_report_apply.json`.**
   Критичность: низкая, если их не добавить в commit.
   Действие: не выполнять `git add .`.

## 11. Готовность

Релизная ветка собрана локально и проверена. Она готова к ручному commit и push после вашего подтверждения. Автоматический commit и push не выполнялись.
