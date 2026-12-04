"""Product.is_serial: sticky latch from 1C seriesID; pricing independent of stock qty."""

from __future__ import annotations

from decimal import Decimal

from django.test import TestCase

from apps.products.models import Category, Product
from apps.products.pricing import unit_price_for_payment
from apps.stores.models import Stock, Store
from integrations.onec.importer import ImportMode, plan_catalog_import_from_xml_strings
from tests.onec_plan_apply_helpers import persist_and_apply_for_tests
from tests.onec_test_utils import (
    TEST_RETAIL_WH_ID,
    TEST_RETAIL_WH_NAME,
    ensure_confirmed_stores,
)

FOLDERS = (
    '<ПапкиНоменклатуры><Папка code="F1" parentCode="" name="Phones"/>'
    "</ПапкиНоменклатуры>"
)


class ProductIsSerialStickyTests(TestCase):
    def setUp(self):
        ensure_confirmed_stores()
        self.cat = Category.objects.create(title="C", slug="ser-c", onec_code="F1")

    def test_create_with_series_id_marks_serial(self):
        products = (
            "<Товары>"
            f'<Товар code="SER-NEW" parentCode="F1" name="Phone New" price="100000" '
            f'quantity="1" sklad="{TEST_RETAIL_WH_NAME}" skladID="{TEST_RETAIL_WH_ID}" '
            f'series="IMEI" seriesID="aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"/>'
            "</Товары>"
        )
        plan = plan_catalog_import_from_xml_strings(FOLDERS, products, mode=ImportMode.APPLY)
        self.assertTrue(plan.apply_allowed, plan.apply_blockers)
        persist_and_apply_for_tests(plan)
        product = Product.objects.get(onec_code="SER-NEW")
        self.assertTrue(product.is_serial)
        self.assertEqual(
            unit_price_for_payment(product.price, "online", is_serial=True),
            Decimal("120000.00"),
        )

    def test_create_without_series_id_is_non_serial(self):
        products = (
            "<Товары>"
            f'<Товар code="NSER-NEW" parentCode="F1" name="Case" price="1000" '
            f'quantity="5" sklad="{TEST_RETAIL_WH_NAME}" skladID="{TEST_RETAIL_WH_ID}"/>'
            "</Товары>"
        )
        plan = plan_catalog_import_from_xml_strings(FOLDERS, products, mode=ImportMode.APPLY)
        self.assertTrue(plan.apply_allowed, plan.apply_blockers)
        persist_and_apply_for_tests(plan)
        product = Product.objects.get(onec_code="NSER-NEW")
        self.assertFalse(product.is_serial)
        self.assertEqual(
            unit_price_for_payment(product.price, "online", is_serial=False),
            Decimal("1000.00"),
        )

    def test_zero_stock_does_not_clear_serial(self):
        product = Product.objects.create(
            title="Phone2",
            slug="ser-phone-2",
            price=Decimal("50000"),
            category=self.cat,
            onec_code="SER-2",
            is_active=True,
            is_serial=True,
        )
        store = Store.objects.get(onec_warehouse_id=TEST_RETAIL_WH_ID)
        Stock.objects.create(
            product=product,
            store=store,
            quantity=1,
            reserved_quantity=0,
            onec_series_id="aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
        )
        products = (
            "<Товары>"
            f'<Товар code="SER-2" parentCode="F1" name="Phone2" price="50000" '
            f'quantity="0" sklad="{TEST_RETAIL_WH_NAME}" skladID="{TEST_RETAIL_WH_ID}"/>'
            "</Товары>"
        )
        plan = plan_catalog_import_from_xml_strings(FOLDERS, products, mode=ImportMode.APPLY)
        self.assertTrue(plan.apply_allowed, plan.apply_blockers)
        persist_and_apply_for_tests(plan)
        product.refresh_from_db()
        self.assertTrue(product.is_serial)

    def test_reappear_with_series_latches_serial(self):
        product = Product.objects.create(
            title="Phone3",
            slug="ser-phone-3",
            price=Decimal("40000"),
            category=self.cat,
            onec_code="SER-3",
            is_active=True,
            is_serial=False,
        )
        products = (
            "<Товары>"
            f'<Товар code="SER-3" parentCode="F1" name="Phone3" price="40000" '
            f'quantity="1" sklad="{TEST_RETAIL_WH_NAME}" skladID="{TEST_RETAIL_WH_ID}" '
            f'series="S" seriesID="11111111-2222-3333-4444-555555555555"/>'
            "</Товары>"
        )
        plan = plan_catalog_import_from_xml_strings(FOLDERS, products, mode=ImportMode.APPLY)
        self.assertTrue(plan.apply_allowed, plan.apply_blockers)
        persist_and_apply_for_tests(plan)
        product.refresh_from_db()
        self.assertTrue(product.is_serial)

    def test_multiple_series_still_serial(self):
        product = Product.objects.create(
            title="Phone4",
            slug="ser-phone-4",
            price=Decimal("70000"),
            category=self.cat,
            onec_code="SER-4",
            is_active=True,
            is_serial=False,
        )
        products = (
            "<Товары>"
            f'<Товар code="SER-4" parentCode="F1" name="Phone4" price="70000" '
            f'quantity="1" sklad="{TEST_RETAIL_WH_NAME}" skladID="{TEST_RETAIL_WH_ID}" '
            f'series="A" seriesID="aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"/>'
            f'<Товар code="SER-4" parentCode="F1" name="Phone4" price="70000" '
            f'quantity="1" sklad="{TEST_RETAIL_WH_NAME}" skladID="{TEST_RETAIL_WH_ID}" '
            f'series="B" seriesID="bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"/>'
            "</Товары>"
        )
        plan = plan_catalog_import_from_xml_strings(FOLDERS, products, mode=ImportMode.APPLY)
        self.assertTrue(plan.apply_allowed, plan.apply_blockers)
        persist_and_apply_for_tests(plan)
        product.refresh_from_db()
        self.assertTrue(product.is_serial)
        self.assertEqual(
            unit_price_for_payment(product.price, "online", is_serial=product.is_serial),
            Decimal("84000.00"),
        )
        self.assertEqual(
            Stock.objects.filter(product=product).exclude(onec_series_id="").count(),
            2,
        )
