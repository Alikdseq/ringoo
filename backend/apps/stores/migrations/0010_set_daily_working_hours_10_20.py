"""Установить всем магазинам единый график: ежедневно 10:00–20:00.

Обратимость: исходные working_hours сохраняются во временной таблице
stores_working_hours_backup_0010 (только в БД, не в models.py) и
восстанавливаются при откате; таблица удаляется в reverse Create/Drop.
"""

import json

from django.db import migrations


WEEKDAYS = (
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
    "saturday",
    "sunday",
)

DAILY_10_20 = {day: "10:00-20:00" for day in WEEKDAYS}

BACKUP_TABLE = "stores_working_hours_backup_0010"

# Портативный DDL: UUID как char(32) без дефисов неудобен — используем
# текстовый PK (str(uuid)), совместимо с SQLite и PostgreSQL.
CREATE_BACKUP_TABLE = f"""
CREATE TABLE {BACKUP_TABLE} (
    store_id varchar(36) NOT NULL PRIMARY KEY,
    working_hours_json text NULL
);
"""

DROP_BACKUP_TABLE = f"DROP TABLE IF EXISTS {BACKUP_TABLE};"


def _serialize_hours(value):
    if value is None:
        return None
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _deserialize_hours(raw):
    if raw is None:
        return None
    return json.loads(raw)


def forwards(apps, schema_editor):
    Store = apps.get_model("stores", "Store")
    alias = schema_editor.connection.alias
    connection = schema_editor.connection

    with connection.cursor() as cursor:
        # Идемпотентность при повторном прогоне на keepdb.
        cursor.execute(DROP_BACKUP_TABLE)
        cursor.execute(CREATE_BACKUP_TABLE)

        for store in Store.objects.using(alias).iterator():
            raw = getattr(store, "working_hours", None)
            cursor.execute(
                f"INSERT INTO {BACKUP_TABLE} (store_id, working_hours_json) VALUES (%s, %s)",
                [str(store.pk), _serialize_hours(raw)],
            )
            store.working_hours = dict(DAILY_10_20)
            store.save(using=alias, update_fields=["working_hours"])


def backwards(apps, schema_editor):
    Store = apps.get_model("stores", "Store")
    alias = schema_editor.connection.alias
    connection = schema_editor.connection

    with connection.cursor() as cursor:
        cursor.execute(f"SELECT store_id, working_hours_json FROM {BACKUP_TABLE}")
        rows = cursor.fetchall()
        by_id = {str(store_id): _deserialize_hours(payload) for store_id, payload in rows}

        for store in Store.objects.using(alias).iterator():
            key = str(store.pk)
            if key not in by_id:
                continue
            restored = by_id[key]
            store.working_hours = {} if restored is None else restored
            store.save(using=alias, update_fields=["working_hours"])

        cursor.execute(DROP_BACKUP_TABLE)


class Migration(migrations.Migration):
    dependencies = [
        ("stores", "0009_stock_product_protect"),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
