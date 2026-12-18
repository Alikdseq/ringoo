"""Массовое is_active должно инвалидировать кэш подборок Popular/Todays."""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from apps.products.models import Category, Product

User = get_user_model()


@override_settings(ADMIN_OTP_ENABLED=False)
class BulkSetActiveCacheTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            phone="79005556677",
            password="pass",
            is_staff=True,
            is_superuser=True,
        )
        self.cat = Category.objects.create(title="BulkCat", slug="bulk-cat")
        self.product = Product.objects.create(
            title="Bulk Phone",
            slug="bulk-phone",
            price=Decimal("1000"),
            category=self.cat,
            is_active=True,
            show_in_popular_now=True,
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

    def test_bulk_deactivate_invalidates_home_collection_cache(self):
        # В test settings default cache — DummyCache; проверяем вызов invalidate, не ключи.
        # Инвалидация выполняется после commit (on_commit) — до него кэш не трогаем.
        with patch(
            "apps.products.catalog_analytics.invalidate_home_collection_cache"
        ) as mocked:
            with self.captureOnCommitCallbacks(execute=True):
                resp = self.client.post(
                    "/api/v1/admin/products/bulk/set-active/",
                    {"product_ids": [str(self.product.pk)], "is_active": False},
                    format="json",
                )
                self.assertEqual(resp.status_code, 200, resp.content)
                self.assertEqual(resp.data["updated"], 1)
                mocked.assert_not_called()
            mocked.assert_called_once()

        self.product.refresh_from_db()
        self.assertFalse(self.product.is_active)

    def test_bulk_noop_does_not_invalidate_cache(self):
        with patch(
            "apps.products.catalog_analytics.invalidate_home_collection_cache"
        ) as mocked:
            with self.captureOnCommitCallbacks(execute=True):
                resp = self.client.post(
                    "/api/v1/admin/products/bulk/set-active/",
                    {"product_ids": [str(self.product.pk)], "is_active": True},
                    format="json",
                )
            self.assertEqual(resp.status_code, 200, resp.content)
            self.assertEqual(resp.data["updated"], 0)
            mocked.assert_not_called()

        self.product.refresh_from_db()
        self.assertTrue(self.product.is_active)
