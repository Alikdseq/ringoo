"""
Публичные агрегаты остатков: только available_quantity > 0.
Формула available = max(0, qty - reserved) не меняется.
"""

from __future__ import annotations

from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from apps.products.models import Category, Product
from apps.products.serializers import ProductDetailSerializer
from apps.stores.models import Stock, Store


class PublicStockPositiveOnlyTests(TestCase):
    def setUp(self):
        self.cat = Category.objects.create(title="C", slug="pub-stock-c")
        self.product = Product.objects.create(
            title="P",
            slug="pub-stock-p",
            price=Decimal("100"),
            category=self.cat,
            is_active=True,
        )
        self.store_a = Store.objects.create(
            name="A", slug="pub-a", address="1", city="М", is_active=True
        )
        self.store_b = Store.objects.create(
            name="B", slug="pub-b", address="2", city="М", is_active=True
        )
        self.store_c = Store.objects.create(
            name="C", slug="pub-c", address="3", city="М", is_active=True
        )
        self.store_d = Store.objects.create(
            name="D", slug="pub-d", address="4", city="М", is_active=True
        )
        self.client = APIClient()

    def test_positive_available_shown(self):
        Stock.objects.create(
            product=self.product, store=self.store_a, quantity=5, reserved_quantity=2
        )
        rows = Stock.aggregated_public_stock_for_product(self.product.pk)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["store"], str(self.store_a.pk))
        self.assertEqual(rows[0]["available_quantity"], 3)
        self.assertEqual(rows[0]["quantity"], 5)

    def test_fully_reserved_hidden(self):
        Stock.objects.create(
            product=self.product, store=self.store_b, quantity=5, reserved_quantity=5
        )
        rows = Stock.aggregated_public_stock_for_product(self.product.pk)
        self.assertEqual(rows, [])

    def test_zero_quantity_hidden(self):
        Stock.objects.create(
            product=self.product, store=self.store_c, quantity=0, reserved_quantity=0
        )
        rows = Stock.aggregated_public_stock_for_product(self.product.pk)
        self.assertEqual(rows, [])

    def test_reserved_over_quantity_hidden(self):
        Stock.objects.create(
            product=self.product, store=self.store_d, quantity=2, reserved_quantity=5
        )
        self.assertEqual(
            Stock.objects.get(product=self.product, store=self.store_d).available_quantity,
            0,
        )
        rows = Stock.aggregated_public_stock_for_product(self.product.pk)
        self.assertEqual(rows, [])

    def test_multi_store_filters_zeros(self):
        Stock.objects.create(
            product=self.product, store=self.store_a, quantity=5, reserved_quantity=2
        )
        Stock.objects.create(
            product=self.product, store=self.store_b, quantity=4, reserved_quantity=4
        )
        Stock.objects.create(
            product=self.product, store=self.store_c, quantity=0, reserved_quantity=0
        )
        Stock.objects.create(
            product=self.product, store=self.store_d, quantity=8, reserved_quantity=3
        )
        rows = Stock.aggregated_public_stock_for_product(self.product.pk)
        by_store = {r["store"]: r["available_quantity"] for r in rows}
        self.assertEqual(set(by_store), {str(self.store_a.pk), str(self.store_d.pk)})
        self.assertEqual(by_store[str(self.store_a.pk)], 3)
        self.assertEqual(by_store[str(self.store_d.pk)], 5)

    def test_series_aggregated_no_duplicate_store(self):
        Stock.objects.create(
            product=self.product,
            store=self.store_a,
            quantity=2,
            reserved_quantity=0,
            onec_series_id="s1",
        )
        Stock.objects.create(
            product=self.product,
            store=self.store_a,
            quantity=3,
            reserved_quantity=1,
            onec_series_id="s2",
        )
        # series2 available=2 → total available=4; один магазин в ответе
        rows = Stock.aggregated_public_stock_for_product(self.product.pk)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["store"], str(self.store_a.pk))
        self.assertEqual(rows[0]["quantity"], 5)
        self.assertEqual(rows[0]["available_quantity"], 4)

    def test_series_all_reserved_hides_store(self):
        Stock.objects.create(
            product=self.product,
            store=self.store_a,
            quantity=2,
            reserved_quantity=2,
            onec_series_id="s1",
        )
        Stock.objects.create(
            product=self.product,
            store=self.store_a,
            quantity=1,
            reserved_quantity=1,
            onec_series_id="s2",
        )
        rows = Stock.aggregated_public_stock_for_product(self.product.pk)
        self.assertEqual(rows, [])

    def test_no_stock_row(self):
        rows = Stock.aggregated_public_stock_for_product(self.product.pk)
        self.assertEqual(rows, [])

    def test_catalog_total_still_includes_reserved_math(self):
        """Агрегат каталога (retail) не меняется: сумма available по всем рядам."""
        Stock.objects.create(
            product=self.product, store=self.store_a, quantity=5, reserved_quantity=2
        )
        Stock.objects.create(
            product=self.product, store=self.store_b, quantity=4, reserved_quantity=4
        )
        self.assertEqual(Stock.available_quantity_retail(self.product.pk), 3)
        # Публичный список — только магазин A
        self.assertEqual(len(Stock.aggregated_public_stock_for_product(self.product.pk)), 1)

    def test_product_stock_api_and_detail(self):
        Stock.objects.create(
            product=self.product, store=self.store_a, quantity=5, reserved_quantity=2
        )
        Stock.objects.create(
            product=self.product, store=self.store_b, quantity=0, reserved_quantity=0
        )
        resp = self.client.get(f"/api/v1/products/products/{self.product.pk}/stock/")
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        rows = body if isinstance(body, list) else body.get("results", body)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["available_quantity"], 3)

        detail = ProductDetailSerializer(self.product).data
        self.assertEqual(len(detail["stock"]), 1)
        self.assertEqual(detail["stock"][0]["available_quantity"], 3)

    def test_store_stock_api_hides_zero_products(self):
        p2 = Product.objects.create(
            title="P2",
            slug="pub-stock-p2",
            price=Decimal("50"),
            category=self.cat,
            is_active=True,
        )
        Stock.objects.create(
            product=self.product, store=self.store_a, quantity=3, reserved_quantity=0
        )
        Stock.objects.create(product=p2, store=self.store_a, quantity=2, reserved_quantity=2)
        rows = Stock.aggregated_public_stock_for_store(self.store_a.pk)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["product"], str(self.product.pk))
        self.assertEqual(rows[0]["available_quantity"], 3)

    def test_admin_raw_stock_still_visible(self):
        """Фильтр только в публичных агрегатах; строки Stock в БД на месте."""
        Stock.objects.create(
            product=self.product, store=self.store_b, quantity=0, reserved_quantity=0
        )
        self.assertEqual(
            Stock.objects.filter(product=self.product, store=self.store_b).count(),
            1,
        )
        self.assertEqual(
            Stock.objects.get(product=self.product, store=self.store_b).quantity,
            0,
        )
