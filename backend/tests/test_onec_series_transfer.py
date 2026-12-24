"""Перемещение серии между складами: абсолютный остаток, без удвоения."""

from __future__ import annotations

from decimal import Decimal

from django.test import TestCase

from apps.products.models import Category, Product
from apps.stores.models import Stock
from integrations.onec.importer import ImportMode, plan_catalog_import_from_xml_strings
from tests.onec_plan_apply_helpers import persist_and_apply_for_tests
from tests.onec_test_utils import ensure_confirmed_stores

BESLAN = "8d9cc921-cea9-11f0-82e3-00155d01c802"
KIROVA = "ae0d8ae3-cea9-11f0-82e3-00155d01c802"
VATUTINA = "9de5e8ce-cea9-11f0-82e3-00155d01c802"

FOLDERS = (
    '<ПапкиНоменклатуры><Папка code="F1" parentCode="" name="Phones"/>'
    "</ПапкиНоменклатуры>"
)


def _xml(*rows: str) -> str:
    return "<Товары>" + "".join(rows) + "</Товары>"


def _row(
    code: str,
    qty: str | int,
    *,
    sklad: str,
    sklad_id: str,
    series: str,
    series_id: str,
    price: str = "100.00",
) -> str:
    return (
        f'<Товар code="{code}" parentCode="F1" name="Phone" '
        f'price="{price}" quantity="{qty}" sklad="{sklad}" skladID="{sklad_id}" '
        f'series="{series}" seriesID="{series_id}"/>'
    )


class SeriesTransferTests(TestCase):
    def setUp(self):
        stores = ensure_confirmed_stores()
        self.beslan = stores[BESLAN]
        self.kirova = stores[KIROVA]
        self.vatutina = stores[VATUTINA]
        self.cat = Category.objects.create(title="Phones", slug="xf-phones", onec_code="F1")
        self.product = Product.objects.create(
            title="iPhone",
            slug="xf-iphone",
            sku="N-MOVE",
            onec_code="N-MOVE",
            price=Decimal("100.00"),
            category=self.cat,
            is_active=True,
        )

    def _stock(self, store, series_id: str, qty: int, *, reserved: int = 0) -> Stock:
        return Stock.objects.create(
            product=self.product,
            store=store,
            quantity=qty,
            reserved_quantity=reserved,
            onec_series_id=series_id,
            onec_series_name=series_id,
        )

    def _apply(self, *rows: str):
        plan = plan_catalog_import_from_xml_strings(
            FOLDERS,
            _xml(*rows),
            mode=ImportMode.APPLY,
        )
        self.assertTrue(plan.apply_allowed, plan.apply_blockers)
        self.assertEqual(plan.stocks_to_zero, [])
        persist_and_apply_for_tests(plan)
        return plan

    def _qty(self, store, series_id: str) -> int:
        return Stock.objects.get(
            product=self.product, store=store, onec_series_id=series_id
        ).quantity

    def test_move_one_series_between_stores(self):
        self._stock(self.beslan, "SERIES-001", 1)
        self._apply(
            _row(
                "N-MOVE",
                1,
                sklad="Кирова",
                sklad_id=KIROVA,
                series="SERIES-001",
                series_id="SERIES-001",
            )
        )
        self.assertEqual(self._qty(self.beslan, "SERIES-001"), 0)
        self.assertEqual(self._qty(self.kirova, "SERIES-001"), 1)
        self.assertEqual(
            Stock.objects.filter(product=self.product, onec_series_id="SERIES-001").count(),
            2,
        )
        total = sum(Stock.objects.filter(product=self.product).values_list("quantity", flat=True))
        self.assertEqual(total, 1)

    def test_move_several_series_of_one_product(self):
        self._stock(self.beslan, "SERIES-001", 1)
        self._stock(self.beslan, "SERIES-002", 1)
        self._apply(
            _row(
                "N-MOVE",
                1,
                sklad="Кирова",
                sklad_id=KIROVA,
                series="SERIES-001",
                series_id="SERIES-001",
            ),
            _row(
                "N-MOVE",
                1,
                sklad="Ватутина",
                sklad_id=VATUTINA,
                series="SERIES-002",
                series_id="SERIES-002",
            ),
        )
        self.assertEqual(self._qty(self.beslan, "SERIES-001"), 0)
        self.assertEqual(self._qty(self.beslan, "SERIES-002"), 0)
        self.assertEqual(self._qty(self.kirova, "SERIES-001"), 1)
        self.assertEqual(self._qty(self.vatutina, "SERIES-002"), 1)
        self.assertEqual(sum(Stock.objects.filter(product=self.product).values_list("quantity", flat=True)), 2)

    def test_other_series_on_source_store_stays(self):
        self._stock(self.beslan, "SERIES-001", 1)
        self._stock(self.beslan, "SERIES-002", 1, reserved=1)
        self._apply(
            _row(
                "N-MOVE",
                1,
                sklad="Кирова",
                sklad_id=KIROVA,
                series="SERIES-001",
                series_id="SERIES-001",
            ),
            _row(
                "N-MOVE",
                1,
                sklad="Беслан",
                sklad_id=BESLAN,
                series="SERIES-002",
                series_id="SERIES-002",
            ),
        )
        self.assertEqual(self._qty(self.beslan, "SERIES-001"), 0)
        self.assertEqual(self._qty(self.kirova, "SERIES-001"), 1)
        kept = Stock.objects.get(
            product=self.product, store=self.beslan, onec_series_id="SERIES-002"
        )
        self.assertEqual(kept.quantity, 1)
        self.assertEqual(kept.reserved_quantity, 1)

    def _assert_series_above_one_blocked(self, *rows: str):
        plan = plan_catalog_import_from_xml_strings(FOLDERS, _xml(*rows), mode=ImportMode.APPLY)
        self.assertFalse(plan.apply_allowed)
        self.assertIn("series_quantity_above_one", {b.get("type") for b in plan.apply_blockers})
        self.assertFalse([s for s in plan.stocks if s.action == "upsert" and s.quantity and int(s.quantity) > 1])
        return plan

    def test_series_quantity_above_one_blocks_move(self):
        self._stock(self.beslan, "SERIES-010", 1)
        self._assert_series_above_one_blocked(
            _row(
                "N-MOVE",
                5,
                sklad="Кирова",
                sklad_id=KIROVA,
                series="SERIES-010",
                series_id="SERIES-010",
            )
        )
        self.assertEqual(self._qty(self.beslan, "SERIES-010"), 1)
        self.assertFalse(Stock.objects.filter(store=self.kirova, onec_series_id="SERIES-010").exists())

    def test_explicit_zero_on_source_is_absolute(self):
        self._stock(self.beslan, "SERIES-001", 1)
        self._apply(
            _row(
                "N-MOVE",
                0,
                sklad="Беслан",
                sklad_id=BESLAN,
                series="SERIES-001",
                series_id="SERIES-001",
            ),
            _row(
                "N-MOVE",
                1,
                sklad="Кирова",
                sklad_id=KIROVA,
                series="SERIES-001",
                series_id="SERIES-001",
            ),
        )
        self.assertEqual(self._qty(self.beslan, "SERIES-001"), 0)
        self.assertEqual(self._qty(self.kirova, "SERIES-001"), 1)
        beslan_rows = Stock.objects.filter(
            product=self.product, store=self.beslan, onec_series_id="SERIES-001"
        )
        self.assertEqual(beslan_rows.count(), 1)

    def test_series_quantities_above_one_block_import_and_keep_stock(self):
        self._stock(self.beslan, "SERIES-BOX", 1)
        self._stock(self.kirova, "SERIES-BOX", 0)
        self._assert_series_above_one_blocked(
            _row(
                "N-MOVE",
                7,
                sklad="Беслан",
                sklad_id=BESLAN,
                series="SERIES-BOX",
                series_id="SERIES-BOX",
            ),
            _row(
                "N-MOVE",
                8,
                sklad="Кирова",
                sklad_id=KIROVA,
                series="SERIES-BOX",
                series_id="SERIES-BOX",
            ),
        )
        self.assertEqual(self._qty(self.beslan, "SERIES-BOX"), 1)
        self.assertEqual(self._qty(self.kirova, "SERIES-BOX"), 0)

    def test_repeat_import_does_not_duplicate_or_change_qty(self):
        self._stock(self.beslan, "SERIES-001", 1)
        rows = (
            _row(
                "N-MOVE",
                1,
                sklad="Кирова",
                sklad_id=KIROVA,
                series="SERIES-001",
                series_id="SERIES-001",
            ),
        )
        self._apply(*rows)
        self._apply(*rows)
        self.assertEqual(self._qty(self.beslan, "SERIES-001"), 0)
        self.assertEqual(self._qty(self.kirova, "SERIES-001"), 1)
        self.assertEqual(
            Stock.objects.filter(product=self.product, onec_series_id="SERIES-001").count(),
            2,
        )
        self.assertTrue(self.product.pk)
        self.product.refresh_from_db()
        self.assertTrue(self.product.is_active)

    def test_reserved_series_survives_repeated_import(self):
        self._stock(self.kirova, "SERIES-R", 1, reserved=1)
        row = _row("N-MOVE", 1, sklad="Кирова", sklad_id=KIROVA, series="SERIES-R", series_id="SERIES-R")
        for _ in range(2):
            self._apply(row)
            kept = Stock.objects.get(product=self.product, store=self.kirova, onec_series_id="SERIES-R")
            self.assertEqual((kept.quantity, kept.reserved_quantity, kept.available_quantity), (1, 1, 0))

    def test_series_quantity_two_blocks_reserved_series_unchanged(self):
        self._stock(self.kirova, "SERIES-2", 1, reserved=1)
        plan = self._assert_series_above_one_blocked(
            _row("N-MOVE", 2, sklad="Кирова", sklad_id=KIROVA, series="SERIES-2", series_id="SERIES-2")
        )
        flagged = [i for i in plan.issues if i.get("type") == "series_quantity_above_one"]
        self.assertEqual((flagged[0]["series_id"], flagged[0]["value"]), ("SERIES-2", "2"))
        kept = Stock.objects.get(product=self.product, store=self.kirova, onec_series_id="SERIES-2")
        self.assertEqual((kept.quantity, kept.reserved_quantity), (1, 1))
        one = plan_catalog_import_from_xml_strings(
            FOLDERS,
            _xml(_row("N-MOVE", 1, sklad="Кирова", sklad_id=KIROVA, series="SERIES-2", series_id="SERIES-2")),
            mode=ImportMode.APPLY,
        )
        self.assertTrue(one.apply_allowed, one.apply_blockers)

    def test_series_absent_from_file_is_not_zeroed(self):
        self._stock(self.beslan, "SERIES-001", 1)
        self._stock(self.beslan, "SERIES-OTHER", 4)
        other = Product.objects.create(
            title="Other",
            slug="xf-other",
            sku="N-OTHER",
            onec_code="N-OTHER",
            price=Decimal("50.00"),
            category=self.cat,
            is_active=True,
        )
        Stock.objects.create(
            product=other,
            store=self.beslan,
            quantity=3,
            reserved_quantity=0,
            onec_series_id="SERIES-001",
        )
        self._apply(
            _row(
                "N-MOVE",
                1,
                sklad="Кирова",
                sklad_id=KIROVA,
                series="SERIES-001",
                series_id="SERIES-001",
            )
        )
        self.assertEqual(self._qty(self.beslan, "SERIES-OTHER"), 4)
        self.assertEqual(
            Stock.objects.get(product=other, store=self.beslan).quantity,
            3,
        )
