"""Установить подтверждённые координаты для магазина Коста, 199.

Источник: OpenStreetMap Nominatim — здание с house_number=199,
«проспект Коста», Владикавказ (osm way 332196784).

Не использовать координаты Коста, 201 (исторически 43.032086, 44.666319).
"""

from decimal import Decimal

from django.db import migrations

KOSTA_SLUG = "kosta-199"
CORRECT_NAME = "Коста, 199"
CORRECT_ADDRESS = "просп. Коста, 199"
CORRECT_CITY = "Владикавказ"
# OSM Nominatim house_number=199, проспект Коста (округление под DecimalField decimal_places=6).
# Исходные OSM: 43.0319105 / 44.6663077.
LAT = Decimal("43.031911")
LON = Decimal("44.666308")
# Явно запрещённые координаты точки 201.
BANNED_LAT = Decimal("43.032086")
BANNED_LON = Decimal("44.666319")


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
    if store.city != CORRECT_CITY:
        store.city = CORRECT_CITY
        update_fields.append("city")

    # Всегда ставим OSM-точку 199 (даже если были null или stale 201).
    if store.latitude != LAT:
        store.latitude = LAT
        update_fields.append("latitude")
    if store.longitude != LON:
        store.longitude = LON
        update_fields.append("longitude")

    if update_fields:
        store.save(update_fields=update_fields)


def backwards(apps, schema_editor):
    Store = apps.get_model("stores", "Store")
    store = Store.objects.filter(slug=KOSTA_SLUG).first()
    if store is None:
        return
    # Откат: убрать pin, чтобы снова не показывать точку 201.
    if store.latitude == LAT and store.longitude == LON:
        store.latitude = None
        store.longitude = None
        store.save(update_fields=["latitude", "longitude"])
    elif store.latitude == BANNED_LAT and store.longitude == BANNED_LON:
        store.latitude = None
        store.longitude = None
        store.save(update_fields=["latitude", "longitude"])


class Migration(migrations.Migration):
    dependencies = [
        ("stores", "0011_fix_kosta_199_address"),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
