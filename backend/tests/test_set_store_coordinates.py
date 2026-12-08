"""Management command: set_store_coordinates (verified addresses + Yandex points)."""

import json
from decimal import Decimal
from io import StringIO
from pathlib import Path

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from apps.stores.models import Store
from apps.stores.serializers import StoreSerializer

DATA_PATH = (
    Path(__file__).resolve().parents[1]
    / "apps"
    / "stores"
    / "data"
    / "store_coordinates_yandex_verified.json"
)


class SetStoreCoordinatesCommandTests(TestCase):
    def setUp(self):
        payload = json.loads(DATA_PATH.read_text(encoding="utf-8"))
        self.rows = payload["stores"]
        # Simulate legacy production labels that must be corrected.
        legacy = {
            "ardon-sovetov-1": ("Ардон, Советов 1", "ул. Советов, 1"),
            "kosta-199": ("Коста, 199", "ул. Коста, 199"),
        }
        for row in self.rows:
            slug = row["slug"]
            name, address = legacy.get(
                slug,
                (row.get("name") or slug, row.get("address") or "Адрес"),
            )
            Store.objects.create(
                name=name,
                slug=slug,
                city=row.get("city") or "Город",
                address=address,
                is_active=True,
                is_warehouse=(slug == "tech-sklad"),
            )

    def test_data_file_has_nine_slugs_and_eight_confirmed_coords(self):
        self.assertEqual(len(self.rows), 9)
        with_coords = [r for r in self.rows if r.get("latitude") and r.get("longitude")]
        skipped = [r for r in self.rows if r.get("status") == "skipped_no_physical_address"]
        pending = [r for r in self.rows if r.get("status") == "pending_verified_coords"]
        self.assertEqual(len(with_coords), 8)
        self.assertEqual(len(skipped), 1)
        self.assertEqual(skipped[0]["slug"], "tech-sklad")
        self.assertEqual(len(pending), 0)
        coords = {(r["latitude"], r["longitude"]) for r in with_coords}
        self.assertEqual(len(coords), 8)

    def test_expected_addresses_and_coordinates_in_json(self):
        by_slug = {r["slug"]: r for r in self.rows}
        self.assertEqual(by_slug["ardon-sovetov-1"]["address"], "ул. Советов, 1Б")
        self.assertEqual(by_slug["kosta-199"]["address"], "просп. Коста, 199")
        self.assertEqual(by_slug["kosta-199"]["name"], "Коста, 199")
        self.assertEqual(by_slug["kosta-199"]["latitude"], "43.031911")
        self.assertEqual(by_slug["kosta-199"]["longitude"], "44.666308")
        self.assertEqual(by_slug["kosta-199"]["status"], "confirmed")
        # Не использовать точку Коста, 201.
        self.assertNotEqual(
            (by_slug["kosta-199"]["latitude"], by_slug["kosta-199"]["longitude"]),
            ("43.032086", "44.666319"),
        )
        self.assertEqual(by_slug["beslan-sigova-52"]["latitude"], "43.191335")
        self.assertEqual(by_slug["beslan-sigova-52"]["longitude"], "44.542137")
        self.assertEqual(by_slug["vatutina-33"]["latitude"], "43.029111")
        self.assertEqual(by_slug["vatutina-33"]["longitude"], "44.689793")
        self.assertEqual(by_slug["vladikavkazskaya-35"]["latitude"], "43.048115")
        self.assertEqual(by_slug["vladikavkazskaya-35"]["longitude"], "44.631762")
        self.assertEqual(by_slug["dovatora-5"]["latitude"], "43.014136")
        self.assertEqual(by_slug["dovatora-5"]["longitude"], "44.662107")
        self.assertEqual(by_slug["kirova-41"]["latitude"], "43.035510")
        self.assertEqual(by_slug["kirova-41"]["longitude"], "44.682544")
        self.assertIsNone(by_slug["tech-sklad"]["latitude"])
        # Старые координаты Коста 201 не должны числиться подтверждёнными для 199.
        self.assertNotIn(
            ("43.032086", "44.666319"),
            {
                (r["latitude"], r["longitude"])
                for r in self.rows
                if r.get("latitude") and r.get("longitude")
            },
        )

    def test_dry_run_does_not_write(self):
        out = StringIO()
        call_command("set_store_coordinates", stdout=out)
        self.assertIn("dry-run", out.getvalue())
        ardon = Store.objects.get(slug="ardon-sovetov-1")
        self.assertEqual(ardon.address, "ул. Советов, 1")
        self.assertIsNone(ardon.latitude)
        kosta = Store.objects.get(slug="kosta-199")
        self.assertEqual(kosta.address, "ул. Коста, 199")

    def test_apply_updates_address_name_and_coordinates_by_slug(self):
        call_command("set_store_coordinates", "--apply")

        ardon = Store.objects.get(slug="ardon-sovetov-1")
        self.assertEqual(ardon.slug, "ardon-sovetov-1")
        self.assertEqual(ardon.address, "ул. Советов, 1Б")
        self.assertEqual(ardon.name, "Ардон, Советов 1Б")
        self.assertEqual(ardon.latitude, Decimal("43.178892"))
        self.assertEqual(ardon.longitude, Decimal("44.304865"))

        kosta = Store.objects.get(slug="kosta-199")
        self.assertEqual(kosta.slug, "kosta-199")
        self.assertEqual(kosta.address, "просп. Коста, 199")
        self.assertEqual(kosta.name, "Коста, 199")
        self.assertEqual(kosta.latitude, Decimal("43.031911"))
        self.assertEqual(kosta.longitude, Decimal("44.666308"))

        dovatora = Store.objects.get(slug="dovatora-5")
        self.assertEqual(dovatora.latitude, Decimal("43.014136"))
        self.assertEqual(dovatora.longitude, Decimal("44.662107"))
        data = StoreSerializer(dovatora).data
        self.assertEqual(data["coordinates"]["latitude"], "43.014136")
        self.assertEqual(data["coordinates"]["longitude"], "44.662107")

        warehouse = Store.objects.get(slug="tech-sklad")
        self.assertIsNone(warehouse.latitude)
        self.assertIsNone(warehouse.longitude)
        self.assertEqual(warehouse.address, "Склад")

        markers_ready = [
            s
            for s in Store.objects.filter(is_active=True)
            if s.latitude is not None and s.longitude is not None
        ]
        self.assertEqual(len(markers_ready), 8)

    def test_apply_replaces_stale_kosta_201_coordinates_with_force(self):
        kosta = Store.objects.get(slug="kosta-199")
        kosta.name = "Коста, 201"
        kosta.address = "ул. Коста, 201"
        kosta.latitude = Decimal("43.032086")
        kosta.longitude = Decimal("44.666319")
        kosta.save(
            update_fields=["name", "address", "latitude", "longitude", "updated_at"]
        )

        # Без --force адрес/имя обновятся, а чужие coords сохранятся (политика команды).
        call_command("set_store_coordinates", "--apply")
        kosta.refresh_from_db()
        self.assertEqual(kosta.name, "Коста, 199")
        self.assertEqual(kosta.address, "просп. Коста, 199")
        self.assertEqual(kosta.latitude, Decimal("43.032086"))

        call_command("set_store_coordinates", "--apply", "--force")
        kosta.refresh_from_db()
        self.assertEqual(kosta.latitude, Decimal("43.031911"))
        self.assertEqual(kosta.longitude, Decimal("44.666308"))
        self.assertNotEqual(
            (str(kosta.latitude), str(kosta.longitude)),
            ("43.032086", "44.666319"),
        )

    def test_reapply_is_idempotent(self):
        call_command("set_store_coordinates", "--apply")
        call_command("set_store_coordinates", "--apply")
        kosta = Store.objects.get(slug="kosta-199")
        self.assertEqual(kosta.address, "просп. Коста, 199")
        self.assertEqual(kosta.latitude, Decimal("43.031911"))
        self.assertEqual(kosta.longitude, Decimal("44.666308"))

    def test_apply_skips_existing_coords_without_force(self):
        call_command("set_store_coordinates", "--apply")
        store = Store.objects.get(slug="kirova-41")
        store.latitude = Decimal("1.000000")
        store.longitude = Decimal("2.000000")
        store.save(update_fields=["latitude", "longitude"])

        call_command("set_store_coordinates", "--apply")
        store.refresh_from_db()
        self.assertEqual(store.latitude, Decimal("1.000000"))
        self.assertEqual(store.longitude, Decimal("2.000000"))
        # Address sync still allowed
        self.assertEqual(store.address, "ул. Кирова, 41")

        call_command("set_store_coordinates", "--apply", "--force")
        store.refresh_from_db()
        self.assertEqual(store.latitude, Decimal("43.035510"))
        self.assertEqual(store.longitude, Decimal("44.682544"))

    def test_missing_slug_raises(self):
        Store.objects.filter(slug="ardon-sovetov-1").delete()
        with self.assertRaises(CommandError):
            call_command("set_store_coordinates", "--apply")
