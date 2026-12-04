"""Исправить публичный адрес kosta-199: Коста, 201 → Коста, 199.

На части стендов/прод в Store остался ошибочный адрес и координаты точки 201.
Координаты 201 нельзя оставлять как pin для 199 — обнуляем.
"""

from django.db import migrations


KOSTA_SLUG = "kosta-199"
CORRECT_NAME = "Коста, 199"
CORRECT_ADDRESS = "просп. Коста, 199"
# Старые координаты Yandex org для Коста, 201 — не использовать для 199.
STALE_LAT = "43.032086"
STALE_LON = "44.666319"


def forwards(apps, schema_editor):
    Store = apps.get_model("stores", "Store")
    store = Store.objects.filter(slug=KOSTA_SLUG).first()
    if store is None:
        return

    update_fields = []
    if store.name != CORRECT_NAME:
        store.name = CORRECT_NAME
        update_fields.append("name")
    if store.address != CORRECT_ADDRESS:
        store.address = CORRECT_ADDRESS
        update_fields.append("address")

    lat = str(store.latitude) if store.latitude is not None else None
    lon = str(store.longitude) if store.longitude is not None else None
    if lat == STALE_LAT and lon == STALE_LON:
        store.latitude = None
        store.longitude = None
        update_fields.extend(["latitude", "longitude"])
    elif store.name == CORRECT_NAME and store.address == CORRECT_ADDRESS:
        # Адрес уже 199, но pin мог остаться от 201 с любыми stale coords —
        # если адрес правили вручную без coords, не трогаем неизвестные coords.
        pass

    # Если в name/address ещё был 201 — coords всегда чистим (не подтверждены для 199).
    if "name" in update_fields or "address" in update_fields:
        if store.latitude is not None or store.longitude is not None:
            store.latitude = None
            store.longitude = None
            if "latitude" not in update_fields:
                update_fields.append("latitude")
            if "longitude" not in update_fields:
                update_fields.append("longitude")

    if update_fields:
        store.save(update_fields=update_fields)


def backwards(apps, schema_editor):
    # Откат к ошибочному 201 не делаем.
    pass


class Migration(migrations.Migration):
    dependencies = [
        ("stores", "0010_set_daily_working_hours_10_20"),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
