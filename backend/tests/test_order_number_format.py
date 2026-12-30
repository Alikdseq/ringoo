"""Новый номер заказа YYYYMMDD-000123: генерация, старые номера, 1С."""

from __future__ import annotations

import re
from datetime import datetime
from decimal import Decimal
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.test import TestCase, override_settings
from django.urls import reverse

from rest_framework.test import APIClient

from apps.orders.models import Order, OrderItem, OrderNumberCounter
from apps.products.models import Category, Product
from apps.stores.models import Stock, Store
from apps.users.models import CustomUser
from integrations.onec.orders import build_order_payload

MOSCOW = ZoneInfo("Europe/Moscow")
NEW_NUMBER = re.compile(r"^\d{8}-\d{6,}$")
INBOUND_URL = "/api/v1/integrations/1c/orders/status/"
INBOUND_TOKEN = "test-onec-inbound-token-32chars-xx"


def _moscow(year, month, day, hour=12):
    return datetime(year, month, day, hour, 0, 0, tzinfo=MOSCOW)


class OrderNumberFormatTests(TestCase):
    def setUp(self):
        self.store = Store.objects.create(
            name="М",
            slug="num-store",
            address="А",
            city="Москва",
            is_active=True,
            onec_warehouse_id="22222222-2222-2222-2222-222222222222",
        )
        cat = Category.objects.create(title="C", slug="num-cat")
        self.product = Product.objects.create(
            title="Phone",
            slug="num-phone",
            price=Decimal("100.00"),
            category=cat,
            is_active=True,
            onec_code="00-NUM-1",
        )
        Stock.objects.create(product=self.product, store=self.store, quantity=20)
        self.client = APIClient()

    def _order(self, **extra):
        fields = {
            "full_name": "Иван",
            "phone": "+79991234567",
            "delivery_type": Order.DELIVERY_PICKUP,
            "store": self.store,
            "payment_type": Order.PAYMENT_CASH,
            "total_amount": Decimal("100.00"),
        }
        fields.update(extra)
        return Order.objects.create(**fields)

    def test_new_order_gets_numeric_number(self):
        with patch("apps.orders.models.timezone.now", return_value=_moscow(2026, 12, 29)):
            order = self._order()
        self.assertEqual(order.order_number, "20261229-000001")
        self.assertRegex(order.order_number, NEW_NUMBER)
        self.assertTrue(order.order_number.split("-", 1)[1].isdigit())

    def test_sequence_increments_and_resets_on_next_day(self):
        with patch("apps.orders.models.timezone.now", return_value=_moscow(2026, 12, 29)):
            first = self._order()
            second = self._order()
        with patch("apps.orders.models.timezone.now", return_value=_moscow(2026, 12, 30)):
            next_day = self._order()
        self.assertEqual(first.order_number, "20261229-000001")
        self.assertEqual(second.order_number, "20261229-000002")
        self.assertEqual(next_day.order_number, "20261230-000001")

    def test_explicit_old_number_is_kept_and_searchable(self):
        old = self._order(order_number="ORD-20260207-abc123")
        self.assertEqual(Order.objects.get(order_number="ORD-20260207-abc123").pk, old.pk)
        user = CustomUser.objects.create_user(phone="+79990001122", email="old@test.com")
        old.user = user
        old.save(update_fields=["user"])
        self.client.force_authenticate(user=user)
        response = self.client.get(reverse("api_v1:orders:order-detail", kwargs={"pk": old.pk}))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["order_number"], "ORD-20260207-abc123")

    def test_checkout_api_returns_new_number(self):
        user = CustomUser.objects.create_user(phone="+79990003344", email="new@test.com")
        self.client.force_authenticate(user=user)
        with patch("apps.orders.models.timezone.now", return_value=_moscow(2026, 12, 29)):
            response = self.client.post(
                reverse("api_v1:orders:order-list-create"),
                {
                    "full_name": "Иван",
                    "phone": "+79991234567",
                    "delivery_type": "pickup",
                    "store": str(self.store.id),
                    "payment_type": "cash",
                    "items": [{"product_id": str(self.product.id), "quantity": 1, "price": "100.00"}],
                    "total_amount": "100.00",
                    "consent_personal_data": True,
                    "consent_offer": True,
                },
                format="json",
            )
        self.assertEqual(response.status_code, 201, response.content)
        number = response.json()["order_number"]
        self.assertEqual(number, "20261229-000001")
        listed = self.client.get(reverse("api_v1:orders:order-list-create"))
        self.assertEqual(listed.status_code, 200)
        self.assertEqual(listed.json()["results"][0]["order_number"], number)

    def test_onec_payload_and_inbound_use_stored_number(self):
        with patch("apps.orders.models.timezone.now", return_value=_moscow(2026, 12, 29)):
            order = self._order(status=Order.STATUS_NEW, payment_status=Order.PAYMENT_STATUS_UNPAID)
        OrderItem.objects.create(
            order=order,
            product=self.product,
            product_title=self.product.title,
            quantity=1,
            price=Decimal("100.00"),
            item_total=Decimal("100.00"),
            source_store=self.store,
            onec_product_code=self.product.onec_code,
        )
        payload = build_order_payload(
            order,
            paid=False,
            client_id="11111111-1111-1111-1111-111111111111",
            warehouse_id="22222222-2222-2222-2222-222222222222",
        )
        self.assertEqual(payload["orderNumber"], order.order_number)
        self.assertEqual(payload["orderId"], str(order.pk))

        client = APIClient()
        body = {
            "order_number": order.order_number,
            "status": "processing",
            "event_id": "evt-num-1",
        }
        with override_settings(ONE_C_INCOMING_TOKEN=INBOUND_TOKEN):
            first = client.post(INBOUND_URL, body, format="json", HTTP_X_ONEC_TOKEN=INBOUND_TOKEN)
            again = client.post(INBOUND_URL, body, format="json", HTTP_X_ONEC_TOKEN=INBOUND_TOKEN)
        self.assertEqual(first.status_code, 200, first.content)
        self.assertEqual(first.json()["order_number"], order.order_number)
        self.assertFalse(first.json()["duplicate"])
        self.assertEqual(again.status_code, 200, again.content)
        self.assertTrue(again.json()["duplicate"])
        order.refresh_from_db()
        self.assertEqual(order.status, Order.STATUS_PROCESSING)
        self.assertEqual(order.order_number, "20261229-000001")

    def test_counter_row_is_per_day(self):
        with patch("apps.orders.models.timezone.now", return_value=_moscow(2026, 12, 29)):
            self._order()
        self.assertEqual(OrderNumberCounter.objects.get(date="20261229").last_value, 1)
        self.assertFalse(OrderNumberCounter.objects.filter(date="20261230").exists())
