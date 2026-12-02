"""Блок 10: автосортировка менеджеров по рейтингу отзывов."""

from decimal import Decimal

from django.test import TestCase
from django.urls import reverse
from rest_framework.test import APIClient

from apps.orders.models import ManagerRating, Order
from apps.stores.models import Manager, Store


class ManagerRatingOrderTests(TestCase):
    def setUp(self):
        self.store = Store.objects.create(
            name="Store A",
            slug="store-a",
            address="addr",
            city="City",
            is_active=True,
        )
        self.m_high = Manager.objects.create(
            name="High Rated",
            slug="high-rated",
            store=self.store,
            is_active=True,
            order=99,
        )
        self.m_mid = Manager.objects.create(
            name="Mid Rated",
            slug="mid-rated",
            store=self.store,
            is_active=True,
            order=1,
        )
        self.m_none = Manager.objects.create(
            name="No Reviews",
            slug="no-reviews",
            store=self.store,
            is_active=True,
            order=0,
        )

        def _rate(manager, stars: int, suffix: str):
            order = Order.objects.create(
                order_number=f"R-{manager.slug}-{suffix}",
                full_name="T",
                phone="+70000000000",
                delivery_type=Order.DELIVERY_PICKUP,
                payment_type=Order.PAYMENT_CASH,
                status=Order.STATUS_CLOSED,
                closure_result=Order.CLOSURE_COMPLETED,
                payment_status=Order.PAYMENT_STATUS_PAID,
                total_amount=Decimal("100"),
            )
            ManagerRating.objects.create(order=order, manager=manager, rating=stars)

        _rate(self.m_high, 5, "1")
        _rate(self.m_high, 5, "2")
        _rate(self.m_high, 4, "3")  # avg 4.67
        _rate(self.m_mid, 4, "1")
        _rate(self.m_mid, 4, "2")  # avg 4.0

        self.client = APIClient()

    def test_managers_sorted_by_rating_not_manual_order(self):
        url = reverse("api_v1:stores:manager-list")
        res = self.client.get(url)
        self.assertEqual(res.status_code, 200)
        names = [m["name"] for m in res.data]
        self.assertEqual(names[:3], ["High Rated", "Mid Rated", "No Reviews"])
        high = next(m for m in res.data if m["slug"] == "high-rated")
        self.assertAlmostEqual(float(high["average_rating"]), 4.666, places=2)
        none = next(m for m in res.data if m["slug"] == "no-reviews")
        self.assertIsNone(none["average_rating"])
