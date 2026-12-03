"""SEC-004: throttle на создание оценки товара (product-rate)."""

from __future__ import annotations

from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from rest_framework.test import APIClient

from apps.orders.models import Order, OrderItem
from apps.products.models import Category, Product
from apps.stores.models import Store

User = get_user_model()

_REST = {
    "DEFAULT_THROTTLE_CLASSES": [
        "rest_framework.throttling.AnonRateThrottle",
        "rest_framework.throttling.UserRateThrottle",
    ],
    "DEFAULT_THROTTLE_RATES": {
        "anon": "10000/hour",
        "user": "10000/hour",
        "anon_read": "10000/hour",
        "user_read": "10000/hour",
        "order_rate": "10000/hour",
        "review_create_anon": "3/hour",
        "review_create": "3/hour",
    },
}


@override_settings(
    REST_FRAMEWORK=_REST,
    CACHES={
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "sec004-throttle",
        },
        "sessions": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "sec004-sessions",
        },
    },
    DEBUG_TOOLBAR_CONFIG={"SHOW_TOOLBAR_CALLBACK": lambda request: False},
)
class Sec004ProductRateThrottleTests(TestCase):
    def setUp(self):
        from django.core.cache import caches

        caches["default"].clear()
        self.client = APIClient()
        self.user = User.objects.create_user(
            username="throttle-buyer",
            email="throttle@example.com",
            password="Pass12345!",
            phone="+79003330001",
        )
        store = Store.objects.create(
            name="S",
            slug="sec4-store",
            city="C",
            address="A",
            is_active=True,
        )
        cat = Category.objects.create(title="C", slug=f"sec4-c-{Category.objects.count()}")
        self.products = []
        self.items = []
        for i in range(5):
            product = Product.objects.create(
                title=f"P{i}",
                slug=f"sec4-p-{i}-{Product.objects.count()}",
                price=Decimal("10"),
                category=cat,
                is_active=True,
            )
            self.products.append(product)
            order = Order.objects.create(
                user=self.user,
                order_number=f"ORD-SEC4-{i}",
                full_name="Buyer",
                phone="+79003330001",
                delivery_type="pickup",
                store=store,
                payment_type="cash",
                status=Order.STATUS_CLOSED,
                closure_result=Order.CLOSURE_COMPLETED,
                total_amount=Decimal("10"),
                delivery_cost=Decimal("0"),
                consent_personal_data=True,
            )
            item = OrderItem.objects.create(
                order=order,
                product=product,
                product_title=product.title,
                quantity=1,
                price=product.price,
                item_total=product.price,
            )
            self.items.append(item)
        self.url = reverse("api_v1:orders:order-product-rate")
        self.client.force_authenticate(self.user)

    def test_within_limit_ok_then_429(self):
        for i in range(3):
            resp = self.client.post(
                self.url,
                {"order_item_id": str(self.items[i].id), "rating": 5},
                format="json",
            )
            self.assertEqual(resp.status_code, 201, resp.content)
        blocked = self.client.post(
            self.url,
            {"order_item_id": str(self.items[3].id), "rating": 5},
            format="json",
        )
        self.assertEqual(blocked.status_code, 429)

    def test_list_not_blocked_by_create_scope(self):
        for i in range(3):
            self.client.post(
                self.url,
                {"order_item_id": str(self.items[i].id), "rating": 5},
                format="json",
            )
        self.assertEqual(
            self.client.post(
                self.url,
                {"order_item_id": str(self.items[4].id), "rating": 5},
                format="json",
            ).status_code,
            429,
        )
        listing = self.client.get(reverse("api_v1:content:review-list"))
        self.assertEqual(listing.status_code, 200)
