"""Админ-флаги → БД → API подборок главной."""

from __future__ import annotations

from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from rest_framework.test import APIClient

from apps.products.catalog_analytics import invalidate_home_collection_cache
from apps.products.models import Category, Product
from apps.products.onec_protection import RINGOO_LOCAL_PRODUCT_FIELDS

User = get_user_model()


@override_settings(ADMIN_OTP_ENABLED=False)
class HomeCollectionAdminFlagsTests(TestCase):
    def setUp(self):
        cache.clear()
        invalidate_home_collection_cache()
        self.admin = User.objects.create_user(
            phone="79008889900",
            password="pass",
            is_staff=True,
            is_superuser=True,
        )
        self.cat = Category.objects.create(title="Phones", slug="phones-flags")
        self.product = Product.objects.create(
            title="Flag Phone",
            slug="flag-phone",
            price=Decimal("1000"),
            category=self.cat,
            is_active=True,
            onec_code="1C-FLAG-1",
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

    def test_patch_flags_persist_and_surface_in_home_api(self):
        patch_url = f"/api/v1/admin/products/{self.product.pk}/patch/"
        resp = self.client.patch(
            patch_url,
            {
                "show_in_popular_now": True,
                "show_in_todays_products": True,
                "description": "local desc",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.product.refresh_from_db()
        self.assertTrue(self.product.show_in_popular_now)
        self.assertTrue(self.product.show_in_todays_products)

        get_resp = self.client.get(f"/api/v1/admin/products/{self.product.pk}/")
        self.assertEqual(get_resp.status_code, 200)
        self.assertTrue(get_resp.data["show_in_popular_now"])
        self.assertTrue(get_resp.data["show_in_todays_products"])

        invalidate_home_collection_cache()
        popular = self.client.get(reverse("api_v1:products:home-popular-now"))
        todays = self.client.get(reverse("api_v1:products:home-todays"))
        self.assertEqual(popular.status_code, 200)
        self.assertEqual(todays.status_code, 200)
        self.assertIn(str(self.product.pk), {str(p["id"]) for p in popular.data["results"]})
        self.assertIn(str(self.product.pk), {str(p["id"]) for p in todays.data["results"]})
        self.assertIn("manual", popular.data["mode"])
        self.assertIn("manual", todays.data["mode"])

    def test_wrong_frontend_path_is_404_correct_path_works(self):
        """Регрессия: /products/home/... без второго products → 404."""
        bad = self.client.get("/api/v1/products/home/popular-now/")
        good = self.client.get("/api/v1/products/products/home/popular-now/")
        self.assertEqual(bad.status_code, 404)
        self.assertEqual(good.status_code, 200)
        self.assertGreaterEqual(good.data["count"], 1)
        self.assertIn("results", good.data)
        self.assertIn("mode", good.data)
        self.assertIsInstance(good.data["results"], list)
        self.assertGreaterEqual(len(good.data["results"]), 1)
        first = good.data["results"][0]
        self.assertIn("id", first)
        self.assertIn("title", first)
        self.assertIn("price", first)

    def test_home_flags_are_ringoo_local_not_onec_managed(self):
        self.assertIn("show_in_popular_now", RINGOO_LOCAL_PRODUCT_FIELDS)
        self.assertIn("show_in_todays_products", RINGOO_LOCAL_PRODUCT_FIELDS)
