"""Блок 7.3: нейтральные ответы track/status + throttle."""

from __future__ import annotations

from copy import deepcopy
from decimal import Decimal

from django.conf import settings
from django.core.cache import cache
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from apps.orders.models import Order
from apps.stores.models import Store

TRACK_DETAIL = (
    "Не удалось найти заказ с указанными данными. Проверьте номер заказа и телефона."
)

_THROTTLE_CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "order-track-enum",
    },
    "sessions": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "order-track-enum-sessions",
    },
}


def _rest_framework_with_rates(**rates):
    rf = deepcopy(settings.REST_FRAMEWORK)
    rf = {**rf, "DEFAULT_THROTTLE_RATES": {**rf.get("DEFAULT_THROTTLE_RATES", {}), **rates}}
    return rf


class _OrderTrackFixtures(TestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()
        self.store = Store.objects.create(
            name="Track Store",
            slug="track-store-enum",
            city="C",
            address="A",
            is_active=True,
        )
        self.order = Order.objects.create(
            order_number="ORD-ENUM-0001",
            full_name="Secret Name",
            phone="+79001112233",
            delivery_type="pickup",
            store=self.store,
            payment_type="cash",
            status="new",
            total_amount=Decimal("100.00"),
            delivery_cost=Decimal("0"),
            consent_personal_data=True,
        )


@override_settings(
    CACHES=_THROTTLE_CACHES,
    REST_FRAMEWORK=_rest_framework_with_rates(
        order_track="1000/minute",
        order_track_number="1000/hour",
    ),
)
class OrderTrackEnumerationTests(_OrderTrackFixtures):
    def test_missing_fields_same_as_wrong_pair(self):
        empty = self.client.post("/api/v1/orders/status/", {}, format="json")
        missing = self.client.post(
            "/api/v1/orders/status/",
            {"order_number": "ORD-ENUM-0001"},
            format="json",
        )
        wrong_phone = self.client.post(
            "/api/v1/orders/status/",
            {"order_number": "ORD-ENUM-0001", "phone": "+79009999999"},
            format="json",
        )
        missing_order = self.client.post(
            "/api/v1/orders/status/",
            {"order_number": "ORD-NO-SUCH", "phone": "+79001112233"},
            format="json",
        )
        for resp in (empty, missing, wrong_phone, missing_order):
            self.assertEqual(resp.status_code, 404, resp.content)
            self.assertEqual(resp.data.get("detail"), TRACK_DETAIL)

    def test_correct_pair_returns_limited_status_without_pii(self):
        resp = self.client.post(
            "/api/v1/orders/status/",
            {"order_number": "ORD-ENUM-0001", "phone": "+79001112233"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertTrue(resp.data.get("guest_token_required"))
        self.assertNotIn("full_name", resp.data)
        self.assertNotIn("phone", resp.data)
        self.assertNotIn("email", resp.data)
        self.assertNotIn("items", resp.data)
        self.assertEqual(resp.data.get("order_number"), "ORD-ENUM-0001")


@override_settings(
    CACHES=_THROTTLE_CACHES,
    REST_FRAMEWORK=_rest_framework_with_rates(
        order_track="3/minute",
        order_track_number="2/hour",
    ),
)
class OrderTrackThrottleTests(_OrderTrackFixtures):
    def test_ip_throttle_applies(self):
        for i in range(3):
            r = self.client.post(
                "/api/v1/orders/status/",
                {"order_number": f"ORD-MISS-{i}", "phone": "+79001112233"},
                format="json",
            )
            self.assertIn(r.status_code, (404, 200))
        blocked = self.client.post(
            "/api/v1/orders/status/",
            {"order_number": "ORD-MISS-X", "phone": "+79001112233"},
            format="json",
        )
        self.assertEqual(blocked.status_code, 429)

    def test_per_order_number_throttle(self):
        cache.clear()
        for _ in range(2):
            r = self.client.post(
                "/api/v1/orders/status/",
                {"order_number": "ORD-ENUM-0001", "phone": "+79009999999"},
                format="json",
            )
            self.assertEqual(r.status_code, 404)
        blocked = self.client.post(
            "/api/v1/orders/status/",
            {"order_number": "ORD-ENUM-0001", "phone": "+79008887766"},
            format="json",
        )
        self.assertEqual(blocked.status_code, 429)
