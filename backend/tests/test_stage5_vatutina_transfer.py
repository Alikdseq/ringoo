"""
Этап 5: самовывоз Ватутина с добором со внутреннего склада tech-sklad.
"""

from __future__ import annotations

import os
import threading
import unittest
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import Group
from django.db import connection
from django.test import TestCase, TransactionTestCase, override_settings
from rest_framework.test import APIClient

from apps.admin_api.permissions import RINGOO_GROUP_ORDERS
from apps.orders.models import Order, OrderItem
from apps.orders.services import cancel_order_and_release_stock, confirm_order_transfer_arrival
from apps.orders.services.transitions import OrderTransitionError, transition_order_status
from apps.orders.tasks import send_order_ready_notification
from apps.products.models import Category, Product
from apps.stores.models import Stock, Store
from apps.users.admin_mfa import issue_tokens_with_admin_mfa
from apps.users.models import CustomUser
from integrations.onec.orders import (
    INTERNAL_WAREHOUSE_SLUG,
    InsufficientStockAtStore,
    plan_and_reserve_for_pickup,
)


def _mk_catalog():
    cat = Category.objects.create(title="C", slug=f"s5-c-{Category.objects.count()}")
    product = Product.objects.create(
        title="Phone S5",
        slug=f"s5-p-{Product.objects.count()}",
        price=Decimal("1000.00"),
        category=cat,
        is_active=True,
        is_serial=False,
    )
    vatutina = Store.objects.create(
        name="Ватутина",
        slug="vatutina-33",
        city="Новосибирск",
        address="ул. Ватутина, 33",
        is_active=True,
        is_warehouse=False,
    )
    tech = Store.objects.create(
        name="Внутренний склад",
        slug=INTERNAL_WAREHOUSE_SLUG,
        city="Новосибирск",
        address="склад",
        is_active=True,
        is_warehouse=True,
    )
    other = Store.objects.create(
        name="Другой магазин",
        slug=f"other-{Store.objects.count()}",
        city="Новосибирск",
        address="ул. Другая",
        is_active=True,
        is_warehouse=False,
    )
    return product, vatutina, tech, other


def _stock(product, store, qty, reserved=0):
    return Stock.objects.create(
        product=product,
        store=store,
        quantity=qty,
        reserved_quantity=reserved,
        onec_series_id="",
    )


def _order_payload(store, product, qty=1, total=None):
    total = total or (Decimal("1000.00") * qty)
    return {
        "from_cart": False,
        "full_name": "Тест Покупатель",
        "phone": "+79001234567",
        "email": None,
        "delivery_type": "pickup",
        "delivery_address": {},
        "store": str(store.id),
        "payment_type": "cash",
        "items": [{"product_id": str(product.id), "quantity": qty}],
        "total_amount": str(total),
        "delivery_cost": "0",
        "bonus_used": "0",
        "consent_personal_data": True,
        "consent_offer": True,
        "consent_marketing": False,
    }


@override_settings(
    CACHES={
        "default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"},
        "sessions": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"},
    },
    CELERY_TASK_ALWAYS_EAGER=True,
)
class Stage5VatutinaTransferTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.product, self.vatutina, self.tech, self.other = _mk_catalog()

    def test_full_local_vatutina_no_transfer(self):
        _stock(self.product, self.vatutina, 3)
        resp = self.client.post(
            "/api/v1/orders/",
            _order_payload(self.vatutina, self.product, qty=2),
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        order = Order.objects.get(pk=resp.json()["id"])
        self.assertEqual(order.transfer_state, Order.TRANSFER_NONE)
        self.assertEqual(order.store_id, self.vatutina.id)
        for item in order.items.all():
            self.assertEqual(item.source_store_id, self.vatutina.id)
        local = Stock.objects.get(product=self.product, store=self.vatutina)
        self.assertEqual(local.reserved_quantity, 2)
        self.assertEqual(local.available_quantity, 1)

    def test_warehouse_only_allows_vatutina_pickup(self):
        _stock(self.product, self.tech, 2)
        resp = self.client.post(
            "/api/v1/orders/",
            _order_payload(self.vatutina, self.product, qty=1),
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        order = Order.objects.get(pk=resp.json()["id"])
        self.assertEqual(order.transfer_state, Order.TRANSFER_AWAITING_ARRIVAL)
        self.assertEqual(order.store_id, self.vatutina.id)
        item = order.items.get()
        self.assertEqual(item.source_store_id, self.tech.id)
        # Физически товар не появился в Ватутина.
        self.assertFalse(
            Stock.objects.filter(product=self.product, store=self.vatutina).exists()
        )
        tech = Stock.objects.get(product=self.product, store=self.tech)
        self.assertEqual(tech.reserved_quantity, 1)
        self.assertEqual(tech.available_quantity, 1)

    def test_split_local_then_warehouse(self):
        _stock(self.product, self.vatutina, 1)
        _stock(self.product, self.tech, 5)
        resp = self.client.post(
            "/api/v1/orders/",
            _order_payload(self.vatutina, self.product, qty=3, total="3000.00"),
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        order = Order.objects.get(pk=resp.json()["id"])
        self.assertEqual(order.transfer_state, Order.TRANSFER_AWAITING_ARRIVAL)
        by_source = {
            str(i.source_store_id): i.quantity for i in order.items.all()
        }
        self.assertEqual(by_source[str(self.vatutina.id)], 1)
        self.assertEqual(by_source[str(self.tech.id)], 2)

    def test_insufficient_both_places(self):
        _stock(self.product, self.vatutina, 1)
        _stock(self.product, self.tech, 1)
        resp = self.client.post(
            "/api/v1/orders/",
            _order_payload(self.vatutina, self.product, qty=3, total="3000.00"),
            format="json",
        )
        self.assertEqual(resp.status_code, 400)

    def test_store_without_priority_queue_cannot_use_warehouse(self):
        """Точки нет в pickup_source_priority.json → только собственный остаток."""
        _stock(self.product, self.tech, 5)
        resp = self.client.post(
            "/api/v1/orders/",
            _order_payload(self.other, self.product, qty=1),
            format="json",
        )
        self.assertEqual(resp.status_code, 400)

    def test_cancel_before_transfer_releases_source(self):
        _stock(self.product, self.tech, 2)
        resp = self.client.post(
            "/api/v1/orders/",
            _order_payload(self.vatutina, self.product),
            format="json",
        )
        order = Order.objects.get(pk=resp.json()["id"])
        cancel_order_and_release_stock(order, reason="test_cancel")
        order.refresh_from_db()
        self.assertTrue(order.is_cancelled())
        tech = Stock.objects.get(product=self.product, store=self.tech)
        self.assertEqual(tech.reserved_quantity, 0)
        self.assertEqual(tech.available_quantity, 2)

    def test_cancel_after_arrival_still_releases(self):
        _stock(self.product, self.tech, 1)
        resp = self.client.post(
            "/api/v1/orders/",
            _order_payload(self.vatutina, self.product),
            format="json",
        )
        order = Order.objects.get(pk=resp.json()["id"])
        confirm_order_transfer_arrival(order)
        order.refresh_from_db()
        self.assertEqual(order.transfer_state, Order.TRANSFER_ARRIVED)
        cancel_order_and_release_stock(order, reason="cancel_after_arrival")
        tech = Stock.objects.get(product=self.product, store=self.tech)
        self.assertEqual(tech.reserved_quantity, 0)

    def test_ready_blocked_until_arrival(self):
        _stock(self.product, self.tech, 1)
        resp = self.client.post(
            "/api/v1/orders/",
            _order_payload(self.vatutina, self.product),
            format="json",
        )
        order = Order.objects.get(pk=resp.json()["id"])
        transition_order_status(order, Order.STATUS_PROCESSING, reason="t")
        with self.assertRaises(OrderTransitionError) as ctx:
            transition_order_status(order, Order.STATUS_READY, reason="t")
        self.assertEqual(ctx.exception.code, "transfer_awaiting_arrival")

        confirm_order_transfer_arrival(order)
        locked = transition_order_status(order, Order.STATUS_READY, reason="t")
        self.assertEqual(locked.status, Order.STATUS_READY)

    def test_ready_notify_only_after_arrival_and_ready(self):
        _stock(self.product, self.tech, 1)
        resp = self.client.post(
            "/api/v1/orders/",
            _order_payload(self.vatutina, self.product),
            format="json",
        )
        order = Order.objects.get(pk=resp.json()["id"])
        with patch("integrations.email_service.send_order_status_change", return_value=True) as send:
            blocked = send_order_ready_notification(order.pk)
            self.assertFalse(blocked["sent"])
            self.assertEqual(blocked["reason"], "not_ready")

            transition_order_status(order, Order.STATUS_PROCESSING, reason="t")
            order.refresh_from_db()
            order.status = Order.STATUS_READY
            order.save(update_fields=["status"])
            still = send_order_ready_notification(order.pk)
            self.assertFalse(still["sent"])
            self.assertEqual(still["reason"], "awaiting_arrival")

            confirm_order_transfer_arrival(order)
            ok = send_order_ready_notification(order.pk)
            self.assertTrue(ok["sent"])
            send.assert_called_once()

            again = send_order_ready_notification(order.pk)
            self.assertFalse(again["sent"])
            self.assertTrue(again.get("skipped"))

    def test_confirm_arrival_idempotent(self):
        _stock(self.product, self.tech, 1)
        resp = self.client.post(
            "/api/v1/orders/",
            _order_payload(self.vatutina, self.product),
            format="json",
        )
        order = Order.objects.get(pk=resp.json()["id"])
        a = confirm_order_transfer_arrival(order)
        b = confirm_order_transfer_arrival(order)
        self.assertEqual(a.transfer_state, Order.TRANSFER_ARRIVED)
        self.assertEqual(b.transfer_state, Order.TRANSFER_ARRIVED)
        self.assertEqual(a.transfer_arrived_at, b.transfer_arrived_at)

    def test_stock_api_hides_warehouse_rows_exposes_internal_available(self):
        _stock(self.product, self.vatutina, 1)
        _stock(self.product, self.tech, 4)
        resp = self.client.get(f"/api/v1/products/products/{self.product.id}/stock/")
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        results = body.get("results", body if isinstance(body, list) else [])
        store_ids = {str(r["store"]) for r in results}
        self.assertIn(str(self.vatutina.id), store_ids)
        self.assertNotIn(str(self.tech.id), store_ids)
        self.assertEqual(body.get("internal_warehouse_available"), 4)

    def test_public_stores_hide_tech_sklad(self):
        resp = self.client.get("/api/v1/stores/")
        self.assertEqual(resp.status_code, 200)
        slugs = {s["slug"] for s in resp.json()["results"]}
        self.assertIn("vatutina-33", slugs)
        self.assertNotIn(INTERNAL_WAREHOUSE_SLUG, slugs)

    def test_plan_helper_split(self):
        _stock(self.product, self.vatutina, 1)
        _stock(self.product, self.tech, 2)
        lines, needs = plan_and_reserve_for_pickup(
            product=self.product,
            quantity=3,
            price=Decimal("1000.00"),
            pickup_store=self.vatutina,
        )
        self.assertTrue(needs)
        self.assertEqual(sum(l["quantity"] for l in lines), 3)
        sources = {str(l["source_store_id"]) for l in lines}
        self.assertEqual(sources, {str(self.vatutina.id), str(self.tech.id)})

    def test_plan_helper_insufficient(self):
        _stock(self.product, self.vatutina, 0)
        _stock(self.product, self.tech, 1)
        with self.assertRaises(InsufficientStockAtStore):
            plan_and_reserve_for_pickup(
                product=self.product,
                quantity=2,
                price=Decimal("1000.00"),
                pickup_store=self.vatutina,
            )

    def test_second_buyer_gets_insufficient_after_first(self):
        _stock(self.product, self.tech, 1)
        first = self.client.post(
            "/api/v1/orders/",
            _order_payload(self.vatutina, self.product),
            format="json",
        )
        self.assertEqual(first.status_code, 201, first.content)
        second = self.client.post(
            "/api/v1/orders/",
            _order_payload(self.vatutina, self.product),
            format="json",
        )
        self.assertEqual(second.status_code, 400)
        self.assertEqual(Order.objects.count(), 1)


@override_settings(
    CACHES={
        "default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"},
        "sessions": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"},
    },
    ADMIN_OTP_ENABLED=False,
    CELERY_TASK_ALWAYS_EAGER=True,
)
class Stage5AdminConfirmArrivalTests(TestCase):
    def setUp(self):
        Group.objects.get_or_create(name=RINGOO_GROUP_ORDERS)
        self.staff = CustomUser.objects.create_user(
            phone="79009990001", password="pass12345", is_staff=True
        )
        self.staff.groups.add(Group.objects.get(name=RINGOO_GROUP_ORDERS))
        self.client = APIClient()
        access, _ = issue_tokens_with_admin_mfa(self.staff)
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {access}")
        self.product, self.vatutina, self.tech, _ = _mk_catalog()
        _stock(self.product, self.tech, 1)
        guest = APIClient()
        resp = guest.post(
            "/api/v1/orders/",
            _order_payload(self.vatutina, self.product),
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.order = Order.objects.get(pk=resp.json()["id"])

    def test_admin_confirm_arrival_endpoint(self):
        resp = self.client.post(
            f"/api/v1/admin/orders/{self.order.id}/confirm-arrival/"
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        data = resp.json()
        self.assertEqual(data["transfer_state"], Order.TRANSFER_ARRIVED)
        self.assertEqual(data["transfer_quantity"], 1)
        self.assertEqual(data["store_name"], self.vatutina.name)
        item = data["items"][0]
        self.assertEqual(item["source_store_name"], self.tech.name)

        again = self.client.post(
            f"/api/v1/admin/orders/{self.order.id}/confirm-arrival/"
        )
        self.assertEqual(again.status_code, 200)
        self.assertEqual(again.json()["transfer_state"], Order.TRANSFER_ARRIVED)


class Stage5ConcurrentReserveTests(TransactionTestCase):
    def setUp(self):
        if os.getenv("RINGOO_TEST_POSTGRES", "").strip().lower() not in ("1", "true", "yes"):
            raise unittest.SkipTest("Set RINGOO_TEST_POSTGRES=1 for concurrent reserve proof")
        if connection.vendor != "postgresql":
            raise unittest.SkipTest("Requires PostgreSQL")
        self.product, self.vatutina, self.tech, _ = _mk_catalog()
        _stock(self.product, self.tech, 1)

    def test_two_buyers_last_unit(self):
        results: list[int] = []

        def buy():
            client = APIClient()
            resp = client.post(
                "/api/v1/orders/",
                _order_payload(self.vatutina, self.product),
                format="json",
            )
            results.append(resp.status_code)

        t1 = threading.Thread(target=buy)
        t2 = threading.Thread(target=buy)
        t1.start()
        t2.start()
        t1.join()
        t2.join()
        self.assertEqual(sorted(results), [201, 400])
        self.assertEqual(Order.objects.count(), 1)
        tech = Stock.objects.get(product=self.product, store=self.tech)
        self.assertEqual(tech.reserved_quantity, 1)
        self.assertEqual(tech.available_quantity, 0)
