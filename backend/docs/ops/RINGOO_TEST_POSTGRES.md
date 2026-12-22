# Тестовая PostgreSQL для concurrency (не production)

Нужна **отдельная** пустая БД `ringoo_test`. Не используйте production `DATABASE_URL`.

## Создание (пример, локальный суперпользователь Postgres)

```sql
CREATE USER ringoo_test WITH PASSWORD 'choose_a_local_password';
CREATE DATABASE ringoo_test OWNER ringoo_test;
```

## Запуск

PowerShell:

```powershell
$env:RINGOO_TEST_POSTGRES = "1"
$env:DATABASE_URL = "postgres://ringoo_test:PASSWORD@127.0.0.1:5432/ringoo_test"
$env:DJANGO_SETTINGS_MODULE = "config.settings.test_postgres"
Set-Location backend
python manage.py test tests.test_stage5_concurrency_postgres tests.test_concurrency_postgres -v 2
```

Журнал операций 1С (порядок блокировок Order → OneCOperation, skip_locked, отмена/выдача/
внешняя отмена параллельно, удаление пользователя, предохранитель). Фейковая 1С, сеть не используется:

```powershell
python manage.py test tests.test_onec_operations_postgres -v 2
```

На SQLite эти тесты пропускаются и **не** считаются доказательством конкурентной безопасности.
