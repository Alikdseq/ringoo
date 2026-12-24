"""Серия — одна единица: стандартная Django Admin и валидация модели Stock не дают сохранить серию > 1."""

from __future__ import annotations

from decimal import Decimal

from django.contrib import admin
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse

from apps.products.models import Category, Product
from apps.stores.admin import StockInline
from apps.stores.models import Stock, StockMovement, Store


@override_settings(ADMIN_OTP_ENABLED=False)
class StockSeriesWriteGuardTests(TestCase):
    def setUp(self):
        self.admin = get_user_model().objects.create_superuser(phone="+79005550001", password="pass12345")
        self.client.force_login(self.admin)
        cat = Category.objects.create(title="C", slug="swg-c")
        self.product = Product.objects.create(title="P", slug="swg-p", price=Decimal("100"), category=cat)
        self.store = Store.objects.create(name="S", slug="swg-s", address="a", city="c", is_active=True)
        self.series = Stock.objects.create(
            product=self.product, store=self.store, quantity=1, onec_series_id="SER-1", onec_series_name="SER-1"
        )

    def _form(self, **overrides):
        data = {
            "product": str(self.product.pk),
            "store": str(self.store.pk),
            "onec_series_id": "SER-2",
            "onec_series_name": "SER-2",
            "quantity": "2",
            "reserved_quantity": "0",
        }
        data.update(overrides)
        return data

    def test_admin_cannot_create_stock(self):
        url = reverse("admin:stores_stock_add")
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.client.post(url, self._form()).status_code, 403)
        self.assertFalse(Stock.objects.filter(onec_series_id="SER-2").exists())

    def test_admin_change_does_not_write_series_quantity(self):
        url = reverse("admin:stores_stock_change", args=[self.series.pk])
        self.assertEqual(self.client.get(url).status_code, 200)
        movements = StockMovement.objects.count()
        self.client.post(url, self._form(onec_series_id="SER-1", onec_series_name="SER-1", quantity="2"))
        self.series.refresh_from_db()
        self.assertEqual((self.series.quantity, self.series.reserved_quantity), (1, 0))
        self.assertEqual(StockMovement.objects.count(), movements)

    def test_store_inline_is_read_only(self):
        request = RequestFactory().get("/")
        request.user = self.admin
        inline = StockInline(Store, admin.site)
        self.assertFalse(inline.has_add_permission(request, self.store))
        self.assertFalse(inline.can_delete)
        self.assertTrue(set(inline.fields) <= set(inline.get_readonly_fields(request, self.store)))

    def test_model_validation_rejects_series_above_one(self):
        new = Stock(product=self.product, store=self.store, quantity=2, onec_series_id="SER-3")
        with self.assertRaises(ValidationError) as ctx:
            new.full_clean()
        self.assertIn("quantity", ctx.exception.message_dict)
        self.series.quantity = 2
        with self.assertRaises(ValidationError):
            self.series.full_clean()

    def test_model_validation_allows_single_series_and_non_serial(self):
        Stock(product=self.product, store=self.store, quantity=1, onec_series_id="SER-4").full_clean()
        Stock(product=self.product, store=self.store, quantity=0, onec_series_id="SER-5").full_clean()
        Stock(product=self.product, store=self.store, quantity=25, onec_series_id="").full_clean()
