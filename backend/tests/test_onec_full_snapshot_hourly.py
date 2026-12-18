"""Задача №2: FULL_SNAPSHOT обнуляет отсутствующие товар/серия/склад по ключу."""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import patch

from django.core.cache import cache
from django.test import TestCase, override_settings

from apps.products.models import Category, Product
from apps.stores.models import Stock
from integrations.onec.catalog_sync import run_scheduled_catalog_sync
from integrations.onec.importer import (
    ImportMode,
    SnapshotPolicy,
    full_snapshot_completeness_block_reason,
    plan_catalog_import_from_xml_strings,
)
from integrations.onec.warehouse_map import CONFIRMED_WAREHOUSE_IDS, CONFIRMED_WAREHOUSES
from tests.onec_plan_apply_helpers import persist_and_apply_for_tests
from tests.onec_test_utils import ensure_confirmed_stores

BESLAN = "8d9cc921-cea9-11f0-82e3-00155d01c802"
KIROVA = "ae0d8ae3-cea9-11f0-82e3-00155d01c802"
VATUTINA = "9de5e8ce-cea9-11f0-82e3-00155d01c802"

FOLDERS = (
    '<ПапкиНоменклатуры><Папка code="F1" parentCode="" name="Phones"/>'
    "</ПапкиНоменклатуры>"
)

LOCMEM = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "full-snapshot-hourly",
    }
}


def _xml(*rows: str) -> str:
    return "<Товары>" + "".join(rows) + "</Товары>"


def _row(
    code: str,
    qty: str | int,
    *,
    sklad: str,
    sklad_id: str,
    price: str = "100.00",
    name: str = "Phone",
    series: str = "",
    series_id: str = "",
) -> str:
    extra = ""
    if series or series_id:
        extra = f' series="{series}" seriesID="{series_id}"'
    return (
        f'<Товар code="{code}" parentCode="F1" name="{name}" '
        f'price="{price}" quantity="{qty}" sklad="{sklad}" skladID="{sklad_id}"'
        f"{extra}/>"
    )


def _rows_for_all_warehouses(code: str = "N-ANCHOR", qty: int = 1) -> list[str]:
    """Строка на каждый confirmed склад — признак полного снимка."""
    return [
        _row(code, qty, sklad=w.onec_name, sklad_id=w.warehouse_id, name="Anchor")
        for w in CONFIRMED_WAREHOUSES
    ]


class FullSnapshotCompletenessTests(TestCase):
    def setUp(self):
        ensure_confirmed_stores()
        Category.objects.create(title="Phones", slug="fs-c", onec_code="F1")

    def test_complete_when_all_confirmed_warehouses_present(self):
        plan = plan_catalog_import_from_xml_strings(
            FOLDERS,
            _xml(*_rows_for_all_warehouses()),
            mode=ImportMode.DRY_RUN,
            snapshot_policy=SnapshotPolicy.FULL_SNAPSHOT.value,
        )
        self.assertIsNone(full_snapshot_completeness_block_reason(plan))
        self.assertTrue(plan.summary.get("full_snapshot_complete"))

    def test_incomplete_when_one_warehouse_missing(self):
        rows = _rows_for_all_warehouses()[:-1]
        plan = plan_catalog_import_from_xml_strings(
            FOLDERS,
            _xml(*rows),
            mode=ImportMode.DRY_RUN,
            snapshot_policy=SnapshotPolicy.FULL_SNAPSHOT.value,
        )
        self.assertEqual(
            full_snapshot_completeness_block_reason(plan),
            "incomplete_warehouses",
        )
        self.assertFalse(plan.summary.get("full_snapshot_complete"))

    def test_unknown_warehouse_is_blocker(self):
        plan = plan_catalog_import_from_xml_strings(
            FOLDERS,
            _xml(
                *_rows_for_all_warehouses(),
                _row(
                    "N-X",
                    1,
                    sklad="Alien",
                    sklad_id="00000000-0000-0000-0000-000000000099",
                ),
            ),
            mode=ImportMode.DRY_RUN,
            snapshot_policy=SnapshotPolicy.FULL_SNAPSHOT.value,
        )
        self.assertFalse(plan.apply_allowed)
        self.assertEqual(full_snapshot_completeness_block_reason(plan), "blockers")


class FullSnapshotZeroingTests(TestCase):
    def setUp(self):
        self.stores = ensure_confirmed_stores()
        self.cat = Category.objects.create(title="Phones", slug="fsz-c", onec_code="F1")
        self.product = Product.objects.create(
            title="iPhone",
            slug="fsz-iphone",
            sku="N-FS",
            onec_code="N-FS",
            price=Decimal("100.00"),
            category=self.cat,
            is_active=True,
        )
        self.beslan = self.stores[BESLAN]
        self.kirova = self.stores[KIROVA]

    def _apply(self, *extra_rows: str):
        plan = plan_catalog_import_from_xml_strings(
            FOLDERS,
            _xml(*_rows_for_all_warehouses("N-ANCHOR"), *extra_rows),
            mode=ImportMode.APPLY,
            snapshot_policy=SnapshotPolicy.FULL_SNAPSHOT.value,
        )
        self.assertTrue(plan.apply_allowed, plan.apply_blockers)
        self.assertIsNone(full_snapshot_completeness_block_reason(plan))
        return plan, persist_and_apply_for_tests(plan)

    def test_missing_product_zeros_all_confirmed_stocks(self):
        Stock.objects.create(
            product=self.product, store=self.beslan, quantity=2, onec_series_id=""
        )
        Stock.objects.create(
            product=self.product, store=self.kirova, quantity=3, onec_series_id=""
        )
        self._apply()  # только якорь, N-FS отсутствует
        self.product.refresh_from_db()
        self.assertTrue(self.product.is_active)
        self.assertEqual(
            Stock.objects.get(
                product=self.product, store=self.beslan, onec_series_id=""
            ).quantity,
            0,
        )
        self.assertEqual(
            Stock.objects.get(
                product=self.product, store=self.kirova, onec_series_id=""
            ).quantity,
            0,
        )

    def test_missing_series_zeros_while_other_series_updates(self):
        Stock.objects.create(
            product=self.product,
            store=self.beslan,
            quantity=1,
            onec_series_id="SERIES-001",
            onec_series_name="SERIES-001",
        )
        Stock.objects.create(
            product=self.product,
            store=self.beslan,
            quantity=1,
            onec_series_id="SERIES-002",
            onec_series_name="SERIES-002",
        )
        self._apply(
            _row(
                "N-FS",
                1,
                sklad="Кирова",
                sklad_id=KIROVA,
                series="SERIES-002",
                series_id="SERIES-002",
            )
        )
        self.assertEqual(
            Stock.objects.get(
                product=self.product, store=self.beslan, onec_series_id="SERIES-001"
            ).quantity,
            0,
        )
        self.assertEqual(
            Stock.objects.get(
                product=self.product, store=self.beslan, onec_series_id="SERIES-002"
            ).quantity,
            0,
        )
        self.assertEqual(
            Stock.objects.get(
                product=self.product, store=self.kirova, onec_series_id="SERIES-002"
            ).quantity,
            1,
        )
        self.assertTrue(Product.objects.filter(pk=self.product.pk, is_active=True).exists())

    def test_series_transfer_old_store_zero_new_store_set(self):
        Stock.objects.create(
            product=self.product,
            store=self.beslan,
            quantity=1,
            onec_series_id="SERIES-001",
        )
        self._apply(
            _row(
                "N-FS",
                1,
                sklad="Кирова",
                sklad_id=KIROVA,
                series="SERIES-001",
                series_id="SERIES-001",
            )
        )
        self.assertEqual(
            Stock.objects.get(
                product=self.product, store=self.beslan, onec_series_id="SERIES-001"
            ).quantity,
            0,
        )
        self.assertEqual(
            Stock.objects.get(
                product=self.product, store=self.kirova, onec_series_id="SERIES-001"
            ).quantity,
            1,
        )
        total = sum(
            Stock.objects.filter(
                product=self.product, onec_series_id="SERIES-001"
            ).values_list("quantity", flat=True)
        )
        self.assertEqual(total, 1)

    def test_series_on_multiple_stores_matches_export(self):
        self._apply(
            _row(
                "N-FS",
                2,
                sklad="Беслан",
                sklad_id=BESLAN,
                series="SERIES-BOX",
                series_id="SERIES-BOX",
            ),
            _row(
                "N-FS",
                5,
                sklad="Кирова",
                sklad_id=KIROVA,
                series="SERIES-BOX",
                series_id="SERIES-BOX",
            ),
        )
        self.assertEqual(
            Stock.objects.get(
                product=self.product, store=self.beslan, onec_series_id="SERIES-BOX"
            ).quantity,
            2,
        )
        self.assertEqual(
            Stock.objects.get(
                product=self.product, store=self.kirova, onec_series_id="SERIES-BOX"
            ).quantity,
            5,
        )

    def test_explicit_zero_row(self):
        Stock.objects.create(
            product=self.product,
            store=self.beslan,
            quantity=4,
            onec_series_id="SERIES-001",
        )
        self._apply(
            _row(
                "N-FS",
                0,
                sklad="Беслан",
                sklad_id=BESLAN,
                series="SERIES-001",
                series_id="SERIES-001",
            )
        )
        self.assertEqual(
            Stock.objects.get(
                product=self.product, store=self.beslan, onec_series_id="SERIES-001"
            ).quantity,
            0,
        )

    def test_repeat_full_snapshot_idempotent(self):
        Stock.objects.create(
            product=self.product, store=self.beslan, quantity=3, onec_series_id=""
        )
        rows = (
            _row("N-FS", 1, sklad="Беслан", sklad_id=BESLAN),
        )
        self._apply(*rows)
        self._apply(*rows)
        self.assertEqual(
            Stock.objects.get(
                product=self.product, store=self.beslan, onec_series_id=""
            ).quantity,
            1,
        )
        self.assertEqual(
            Stock.objects.filter(
                product=self.product, store=self.beslan, onec_series_id=""
            ).count(),
            1,
        )
        self.assertEqual(
            sum(Stock.objects.filter(product=self.product).values_list("quantity", flat=True)),
            1,
        )
        self.product.refresh_from_db()
        self.assertTrue(self.product.is_active)

    def test_present_only_still_keeps_missing_product_stock(self):
        Stock.objects.create(
            product=self.product, store=self.beslan, quantity=9, onec_series_id=""
        )
        plan = plan_catalog_import_from_xml_strings(
            FOLDERS,
            _xml(*_rows_for_all_warehouses("N-ANCHOR")),
            mode=ImportMode.APPLY,
            snapshot_policy=SnapshotPolicy.PRESENT_ONLY.value,
        )
        self.assertEqual(plan.stocks_to_zero, [])
        persist_and_apply_for_tests(plan)
        self.assertEqual(
            Stock.objects.get(
                product=self.product, store=self.beslan, onec_series_id=""
            ).quantity,
            9,
        )


@override_settings(CACHES=LOCMEM)
class ScheduledFullSnapshotGateTests(TestCase):
    def setUp(self):
        cache.clear()
        ensure_confirmed_stores()
        Category.objects.create(title="Phones", slug="sfs-c", onec_code="F1")

    def test_incomplete_export_does_not_call_apply(self):
        incomplete_xml = _xml(
            *[
                _row("N-A", 1, sklad=w.onec_name, sklad_id=w.warehouse_id)
                for w in list(CONFIRMED_WAREHOUSES)[:-1]
            ]
        )

        def fake_import(**kwargs):
            if kwargs.get("dry_run", True):
                plan = plan_catalog_import_from_xml_strings(
                    FOLDERS,
                    incomplete_xml,
                    mode=ImportMode.DRY_RUN,
                    snapshot_policy=SnapshotPolicy.FULL_SNAPSHOT.value,
                )
                from integrations.onec.plan_store import persist_plan_after_dry_run

                row = persist_plan_after_dry_run(plan)
                return {
                    "status": "success",
                    "errors_count": 0,
                    "warnings_count": 0,
                    "anomalies_count": 0,
                    "plan_id": str(row.plan_id),
                    "plan_checksum": row.checksum,
                    "summary": {
                        **(plan.summary or {}),
                        "plan_id": str(row.plan_id),
                        "plan_checksum": row.checksum,
                        "snapshot_policy": SnapshotPolicy.FULL_SNAPSHOT.value,
                        "anomalies_count": 0,
                        "errors_count": 0,
                        "blockers_count": int((plan.summary or {}).get("blockers_count") or 0),
                        "apply_blockers": len(plan.apply_blockers),
                        "apply_allowed": plan.apply_allowed,
                    },
                }
            raise AssertionError("APPLY must not run for incomplete snapshot")

        with (
            patch(
                "integrations.onec.catalog_sync.run_catalog_import",
                side_effect=fake_import,
            ),
            patch(
                "integrations.onec.importer.diagnose_reserved_over_quantity",
                return_value={"anomaly_count": 0},
            ),
        ):
            result = run_scheduled_catalog_sync()
        self.assertEqual(result["reason"], "incomplete_warehouses")
        self.assertFalse(result["applied"])

    def test_fetch_error_does_not_zero_stocks(self):
        product = Product.objects.create(
            title="Keep",
            slug="sfs-keep",
            sku="N-KEEP",
            onec_code="N-KEEP",
            price=Decimal("10"),
            category=Category.objects.get(onec_code="F1"),
            is_active=True,
        )
        store = ensure_confirmed_stores()[BESLAN]
        Stock.objects.create(product=product, store=store, quantity=7, onec_series_id="")

        with (
            patch(
                "integrations.onec.catalog_sync.run_catalog_import",
                return_value={
                    "status": "failed",
                    "errors_count": 1,
                    "summary": {"stop_reason": "1C down"},
                },
            ),
            patch(
                "integrations.onec.importer.diagnose_reserved_over_quantity",
                return_value={"anomaly_count": 0},
            ),
        ):
            result = run_scheduled_catalog_sync()
        self.assertEqual(result["reason"], "dry_run_failed")
        self.assertFalse(result["applied"])
        self.assertEqual(
            Stock.objects.get(product=product, store=store, onec_series_id="").quantity,
            7,
        )

    def test_parse_blocker_does_not_apply(self):
        bad_xml = _xml(
            *_rows_for_all_warehouses(),
            _row("N-BAD", "abc", sklad="Беслан", sklad_id=BESLAN),
        )

        def fake_import(**kwargs):
            if not kwargs.get("dry_run", True):
                raise AssertionError("APPLY must not run")
            plan = plan_catalog_import_from_xml_strings(
                FOLDERS,
                bad_xml,
                mode=ImportMode.DRY_RUN,
                snapshot_policy=SnapshotPolicy.FULL_SNAPSHOT.value,
            )
            from integrations.onec.plan_store import persist_plan_after_dry_run

            # blockers → dry-run status may still be partial; emulate gate input
            row = persist_plan_after_dry_run(plan)
            return {
                "status": "success" if plan.apply_allowed else "partial_success",
                "errors_count": 1 if not plan.apply_allowed else 0,
                "warnings_count": 0,
                "anomalies_count": 0,
                "plan_id": str(row.plan_id),
                "plan_checksum": row.checksum,
                "summary": {
                    **(plan.summary or {}),
                    "plan_id": str(row.plan_id),
                    "plan_checksum": row.checksum,
                    "snapshot_policy": SnapshotPolicy.FULL_SNAPSHOT.value,
                    "errors_count": plan.summary.get("errors_count", 1),
                    "blockers_count": plan.summary.get("blockers_count", 1),
                    "apply_blockers": len(plan.apply_blockers),
                    "apply_allowed": plan.apply_allowed,
                },
            }

        with (
            patch(
                "integrations.onec.catalog_sync.run_catalog_import",
                side_effect=fake_import,
            ),
            patch(
                "integrations.onec.importer.diagnose_reserved_over_quantity",
                return_value={"anomaly_count": 0},
            ),
        ):
            result = run_scheduled_catalog_sync()
        self.assertIn(result["reason"], {"dry_run_not_success", "blockers", "errors"})
        self.assertFalse(result["applied"])

    def test_confirmed_warehouse_count(self):
        self.assertEqual(len(CONFIRMED_WAREHOUSE_IDS), 9)
