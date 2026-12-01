"""Оценка менеджера: только авторизованный + завершённый заказ (is_fulfilled)."""

from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from apps.orders.models import ManagerRating, Order
from apps.stores.models import Manager, Store

User = get_user_model()


class OrderRateCompletedOnlyTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.user = User.objects.create_user(
            username="owner",
            email="owner@example.com",
            password="Pass12345!",
            phone="+79001110001",
        )
        self.other = User.objects.create_user(
            username="other",
            email="other@example.com",
            password="Pass12345!",
            phone="+79001110002",
        )
        self.store = Store.objects.create(
            name="Store", slug="store-rate-done", city="C", address="A", is_active=True
        )
        self.manager = Manager.objects.create(
            name="Mgr",
            slug="mgr-rate-done",
            store=self.store,
            is_active=True,
            order=0,
        )
        self.other_store = Store.objects.create(
            name="Other", slug="store-rate-other", city="C", address="B", is_active=True
        )
        self.other_manager = Manager.objects.create(
            name="OtherMgr",
            slug="mgr-rate-other",
            store=self.other_store,
            is_active=True,
            order=0,
        )

    def _order(self, **kwargs):
        defaults = dict(
            user=self.user,
            order_number="ORD-DONE-001",
            full_name="Owner",
            phone="+79001110001",
            delivery_type="pickup",
            store=self.store,
            payment_type="cash",
            status="closed",
            closure_result="completed",
            total_amount=Decimal("100.00"),
            delivery_cost=Decimal("0"),
            consent_personal_data=True,
        )
        defaults.update(kwargs)
        return Order.objects.create(**defaults)

    def test_unauthenticated_rejected(self):
        order = self._order()
        resp = self.client.post(
            "/api/v1/orders/rate/",
            {"order_id": str(order.id), "manager_id": str(self.manager.id), "rating": 5},
            format="json",
        )
        self.assertEqual(resp.status_code, 401)

    def test_rejects_non_fulfilled_order(self):
        order = self._order(status="processing", closure_result=None, order_number="ORD-PROC-1")
        self.client.force_authenticate(self.user)
        resp = self.client.post(
            "/api/v1/orders/rate/",
            {"order_id": str(order.id), "manager_id": str(self.manager.id), "rating": 5},
            format="json",
        )
        self.assertEqual(resp.status_code, 400)
        self.assertIn("завершён", resp.json()["detail"].lower())

    def test_rejects_cancelled_order(self):
        order = self._order(
            status="closed",
            closure_result="cancelled",
            order_number="ORD-CANC-1",
        )
        self.client.force_authenticate(self.user)
        resp = self.client.post(
            "/api/v1/orders/rate/",
            {"order_id": str(order.id), "manager_id": str(self.manager.id), "rating": 5},
            format="json",
        )
        self.assertEqual(resp.status_code, 400)

    def test_rejects_foreign_order(self):
        order = self._order()
        self.client.force_authenticate(self.other)
        resp = self.client.post(
            "/api/v1/orders/rate/",
            {"order_id": str(order.id), "manager_id": str(self.manager.id), "rating": 5},
            format="json",
        )
        self.assertEqual(resp.status_code, 404)

    def test_accepts_manager_other_store(self):
        order = self._order()
        self.client.force_authenticate(self.user)
        resp = self.client.post(
            "/api/v1/orders/rate/",
            {
                "order_id": str(order.id),
                "manager_id": str(self.other_manager.id),
                "rating": 5,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(ManagerRating.objects.get(order=order).manager_id, self.other_manager.id)

    def test_accepts_fulfilled_and_rejects_duplicate(self):
        order = self._order()
        self.client.force_authenticate(self.user)
        ok = self.client.post(
            "/api/v1/orders/rate/",
            {"order_id": str(order.id), "manager_id": str(self.manager.id), "rating": 4},
            format="json",
        )
        self.assertEqual(ok.status_code, 201, ok.content)
        self.assertEqual(ManagerRating.objects.filter(order=order).count(), 1)

        dup = self.client.post(
            "/api/v1/orders/rate/",
            {"order_id": str(order.id), "manager_id": str(self.manager.id), "rating": 5},
            format="json",
        )
        self.assertEqual(dup.status_code, 400)
        self.assertEqual(ManagerRating.objects.filter(order=order).count(), 1)

    def test_accepts_rating_without_manager(self):
        order = self._order(order_number="ORD-NO-MGR")
        self.client.force_authenticate(self.user)
        resp = self.client.post(
            "/api/v1/orders/rate/",
            {"order_id": str(order.id), "rating": 5, "comment": "Онлайн заказ"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        rating = ManagerRating.objects.get(order=order)
        self.assertIsNone(rating.manager_id)

    def test_accepts_when_store_has_no_managers(self):
        empty_store = Store.objects.create(
            name="Empty", slug="store-empty-mgr", city="C", address="A", is_active=True
        )
        order = self._order(order_number="ORD-EMPTY-MGR", store=empty_store)
        self.client.force_authenticate(self.user)
        resp = self.client.post(
            "/api/v1/orders/rate/",
            {"order_id": str(order.id), "rating": 4},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertIsNone(ManagerRating.objects.get(order=order).manager_id)

    def test_manager_list_average_null_without_ratings(self):
        resp = self.client.get("/api/v1/stores/managers/")
        self.assertEqual(resp.status_code, 200)
        row = next(r for r in resp.json() if str(r["id"]) == str(self.manager.id))
        self.assertEqual(row["ratings_count"], 0)
        self.assertIsNone(row["average_rating"])
