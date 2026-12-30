# Чеклист релиза `/opt/ringo`

Этот документ описывает локально подготовленный релиз из рабочего дерева `C:\ringoo-wt-release-final`, ветка `release/final-preproduction-2026-12`. На сервер ничего не выкладывалось. Секреты в файл не входят.

Связанные инструкции и отчёты:

- `docs/PRODUCTION_DEPLOY.md`
- `docs/PRODUCTION_DEPLOYMENT_CHECKLIST.md`
- `docs/ops/ROLLBACK_PROCEDURE.md`
- `docs/ops/BACKUP_AND_RESTORE.md`
- `docs/payments/YOOKASSA_INTEGRATION.md`
- `docs/security/NPM_AUDIT_DECEMBER_2026.md`
- `docs/reports/FINAL_RELEASE_READINESS_REPORT.md`
- `docs/reports/POSTGRESQL_CONCURRENCY_TEST_REPORT.md`

## Что входит в релиз

1. Next.js `16.5.3` и закрытие npm audit до 0 уязвимостей.
2. Незакоммиченные доработки Ringoo: ЮKassa, первый и второй чек, статусы заказа, номер заказа, входящие статусы 1С.
3. Пустые налоговые параметры блокируют чек. Коды НДС, `tax_system_code` и предмет расчёта не подставляются автоматически.
4. Миграции `orders.0017`, `payments.0006`, `payments.0007` и `stores.0014`.

## Блокеры до включения онлайн-оплаты

Бухгалтер ещё не подтвердил:

- дату перехода на НДС 5%
- предыдущую ставку
- `vat_code` первого и второго чека
- `tax_system_code`
- предмет расчёта `commodity`
- коды маркировки с марта

Пока пусты `YOOKASSA_RECEIPT_VAT_CODE`, `YOOKASSA_RECEIPT_SETTLEMENT_VAT_CODE` или `YOOKASSA_RECEIPT_PAYMENT_SUBJECT`, онлайн-оплата и второй чек не отправляются. Сайт при этом может работать с оплатой при получении.

Реальная оплата ЮKassa и проверка второго чека на production ещё не выполнялись. Эти проверки остаются предстоящими.

## Порядок выкладки на `/opt/ringo`

Выполнять только после отдельного разрешения. Команды ниже — шаблон, без секретов. Источник сборки — релизное дерево после commit, не исходные worktree.

1. Зафиксировать текущие `RINGOO_IMAGE_TAG`, `RINGOO_GIT_SHA`, `RINGOO_RELEASE`.
2. Сделать backup БД и media (`docs/ops/BACKUP_AND_RESTORE.md`).
3. Проверить, что в `.env.production` онлайн-оплата выключена, пока бухгалтер не подтвердит коды:

```text
YOOKASSA_ENABLED=0
NEXT_PUBLIC_ONLINE_PAYMENT_ENABLED=0
YOOKASSA_RECEIPT_VAT_CODE=
YOOKASSA_RECEIPT_PAYMENT_SUBJECT=
YOOKASSA_RECEIPT_SETTLEMENT_VAT_CODE=
```

4. Собрать образы из проверенного релизного дерева:

```bash
cd /opt/ringo
docker compose -f docker-compose.yml -f docker-compose.prod.yml \
  --env-file .env.production config
docker compose -f docker-compose.yml -f docker-compose.prod.yml \
  --env-file .env.production up -d --build
```

5. Применить миграции после backup:

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml exec web \
  python manage.py migrate --noinput
```

Ожидаемые новые миграции:

- `orders.0017_order_number_counter` зависит от `orders.0016`
- `payments.0006_payment_receipt_snapshot` зависит от `payments.0005`
- `payments.0007_settlement_receipt` зависит от `orders.0016` и `payments.0006`
- `stores.0014_alter_store_is_warehouse_alter_store_working_hours` зависит от `stores.0013`; меняет только `verbose_name` и `help_text`

6. Проверить на сервере после выкладки. Это предстоящие production-проверки, локально они не выполнялись:

- `GET /health/`
- витрина, каталог, корзина, заказ с оплатой при получении
- Celery worker и beat на том же tag, что web
- в логах нет автоподстановки налоговых кодов

7. Онлайн-оплату включать только после письменного ответа бухгалтера и отдельного smoke на тестовом магазине ЮKassa. Реальный платёж и второй чек на production пока не проверялись.

## Откат

### Код без отката схемы

Если миграции `0006` / `0007` / `0017` / `stores.0014` ещё не применялись:

1. Вернуть предыдущий `RINGOO_IMAGE_TAG`.
2. Поднять compose без `--build`.
3. Проверить `/health/`, витрину и Celery.

### После миграций

Автоматический reverse migrate не использовать.

1. Остановить входящий трафик.
2. Не делать restore поверх production без решения владельца.
3. На изолированной БД проверить pre-migration backup.
4. Если старый код несовместим с новой схемой — hotfix вперёд или согласованный restore drill.

Запрещено: `docker compose down -v`, удаление файлов миграций, restore production без письменного разрешения.

## Локальные проверки, которые уже пройдены в релизном дереве

Источник: `docs/reports/FINAL_RELEASE_READINESS_REPORT.md` и `docs/reports/POSTGRESQL_CONCURRENCY_TEST_REPORT.md`.

- рабочее дерево: `C:\ringoo-wt-release-final`
- ветка: `release/final-preproduction-2026-12`
- полный backend на SQLite: 1761 тест, OK, skipped=42
- целевые платежи / чеки / 1С: 159 OK
- PostgreSQL concurrency suite: 40 тестов, OK, дважды; финальный повторный прогон 327.482s
- конкурентное создание второго фискального чека покрыто `backend/tests/test_settlement_receipt_postgres.py`
- в логах PostgreSQL-прогонов нет обращений к внешнему API ЮKassa
- `stores.0014` на изолированной БД применена, повторно применена, откатена к `stores.0013` и снова применена
- frontend: 245 тестов, type-check, lint без ошибок, production build
- `npm audit` и `npm audit --omit=dev`: 0 уязвимостей
- Docker frontend на Node 20: `GET /api/health` → 200

Полный `docker compose up` стека проекта, production compose, production env и production gunicorn локально не запускались.

## Предстоящие production-проверки

После разрешённой выкладки ещё нужно выполнить:

- health, витрину, оплату при получении, Celery
- применение миграций на серверной БД
- реальную оплату ЮKassa
- регистрацию первого чека
- второй чек после `closed` + `completed`

Эти пункты локальными тестами не закрыты.
