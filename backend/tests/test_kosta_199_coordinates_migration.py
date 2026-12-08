"""Data migration 0012: координаты Коста, 199 (не 201)."""

from __future__ import annotations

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
        / "0012_set_kosta_199_coordinates.py"
    )
    spec = importlib.util.spec_from_file_location("kosta_199_coords_mig", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module.forwards


class Kosta199CoordinatesMigrationTests(TestCase):
    def test_forwards_sets_osm_199_and_not_201(self):
        forwards = _load_forwards()
        store = Store.objects.create(
            name="Коста, 201",
            slug="kosta-199",
            city="Владикавказ",
            address="просп. Коста, 201",
            latitude=Decimal("43.032086"),
            longitude=Decimal("44.666319"),
            is_active=True,
        )
        forwards(apps, None)
        store.refresh_from_db()
        self.assertEqual(store.name, "Коста, 199")
        self.assertEqual(store.address, "просп. Коста, 199")
        self.assertEqual(store.latitude, Decimal("43.031911"))
        self.assertEqual(store.longitude, Decimal("44.666308"))
        self.assertNotEqual(
            (str(store.latitude), str(store.longitude)),
            ("43.032086", "44.666319"),
        )
