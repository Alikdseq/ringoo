"""Data migration 0011: Коста 201 → 199 в актуальной записи Store."""

import importlib.util
from decimal import Decimal
from pathlib import Path

from django.apps import apps
from django.test import TestCase

from apps.stores.models import Store


def _load_forwards():
    path = (
        Path(__file__).resolve().parents[1]
        / "apps"
        / "stores"
        / "migrations"
        / "0011_fix_kosta_199_address.py"
    )
    spec = importlib.util.spec_from_file_location("kosta_199_mig", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module.forwards


class Kosta199AddressMigrationTests(TestCase):
    def test_forwards_replaces_201_and_clears_stale_coords(self):
        forwards = _load_forwards()
        store = Store.objects.create(
            name="Коста, 201",
            slug="kosta-199",
            city="Владикавказ",
            address="ул. Коста, 201",
            latitude=Decimal("43.032086"),
            longitude=Decimal("44.666319"),
            is_active=True,
        )
        forwards(apps, None)
        store.refresh_from_db()
        self.assertEqual(store.name, "Коста, 199")
        self.assertEqual(store.address, "просп. Коста, 199")
        self.assertIsNone(store.latitude)
        self.assertIsNone(store.longitude)

    def test_forwards_noop_when_already_correct_without_coords(self):
        forwards = _load_forwards()
        store = Store.objects.create(
            name="Коста, 199",
            slug="kosta-199",
            city="Владикавказ",
            address="просп. Коста, 199",
            is_active=True,
        )
        forwards(apps, None)
        store.refresh_from_db()
        self.assertEqual(store.name, "Коста, 199")
        self.assertEqual(store.address, "просп. Коста, 199")
