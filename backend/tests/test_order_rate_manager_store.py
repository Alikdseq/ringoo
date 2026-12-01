"""Оценка заказа: любой активный менеджер компании (не только магазин заказа)."""

from __future__ import annotations

import uuid
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from apps.orders.models import ManagerRating, Order
from apps.stores.models import Manager, Store

User = get_user_model()


class OrderRateManagerStoreTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.user = User.objects.create_user(
            username="rater",
            email="rater@example.com",
            password="Pass12345!",
            phone="+79001112233",
        )
        self.store_a = Store.objects.create(
            name="Store A", slug="store-a-rate", city="C", address="A", is_active=True
        )
        self.store_b = Store.objects.create(
            name="Store B", slug="store-b-rate", city="C", address="B", is_active=True
        )
        self.manager_a = Manager.objects.create(
            name="Manager A",
            slug="manager-a-rate",
            store=self.store_a,
            is_active=True,
            order=0,
        )
        self.manager_a2 = Manager.objects.create(
            name="Manager A2",
            slug="manager-a2-rate",
            store=self.store_a,
            is_active=True,
            order=1,
        )
        self.manager_b = Manager.objects.create(
            name="Manager B",
            slug="manager-b-rate",
            store=self.store_b,
            is_active=True,
            order=0,
        )
        self.inactive = Manager.objects.create(
            name="Inactive",
            slug="manager-inactive-rate",
            store=self.store_b,
            is_active=False,
            order=9,
        )
        self.order = Order.objects.create(
            user=self.user,
            order_number="ORD-TEST-RATE01",
            full_name="Test User",
            phone="+79001112233",
            delivery_type="pickup",
            store=self.store_a,
            payment_type="cash",
            status="closed",
            closure_result="completed",
            total_amount=Decimal("100.00"),
            delivery_cost=Decimal("0"),
            consent_personal_data=True,
        )
        self.client.force_authenticate(self.user)

    def test_accepts_manager_from_other_store(self):
        resp = self.client.post(
            "/api/v1/orders/rate/",
            {
                "order_id": str(self.order.id),
                "manager_id": str(self.manager_b.id),
                "rating": 5,
                "comment": "ok",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(str(resp.data["manager"]), str(self.manager_b.id))
        rating = ManagerRating.objects.get(order=self.order)
        self.assertEqual(rating.manager_id, self.manager_b.id)

    def test_accepts_manager_from_same_store(self):
        resp = self.client.post(
            "/api/v1/orders/rate/",
            {
                "order_id": str(self.order.id),
                "manager_id": str(self.manager_a2.id),
                "rating": 5,
                "comment": "great",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(str(resp.data["manager"]), str(self.manager_a2.id))

    def test_rejects_inactive_manager(self):
        resp = self.client.post(
            "/api/v1/orders/rate/",
            {
                "order_id": str(self.order.id),
                "manager_id": str(self.inactive.id),
                "rating": 5,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400)

    def test_rejects_non_manager_uuid(self):
        resp = self.client.post(
            "/api/v1/orders/rate/",
            {
                "order_id": str(self.order.id),
                "manager_id": str(uuid.uuid4()),
                "rating": 5,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400)

    def test_optional_manager_when_not_provided(self):
        """Менеджер необязателен: без manager_id отзыв сохраняется без привязки."""
        self.manager_a2.is_active = False
        self.manager_a2.save(update_fields=["is_active"])
        resp = self.client.post(
            "/api/v1/orders/rate/",
            {
                "order_id": str(self.order.id),
                "rating": 5,
                "comment": "great",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertIsNone(resp.data.get("manager"))
