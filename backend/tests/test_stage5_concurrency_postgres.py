"""
Stage 5 concurrency proofs — только PostgreSQL.

  set RINGOO_TEST_POSTGRES=1
  set DATABASE_URL=postgres://USER:PASS@127.0.0.1:5432/ringoo_test
  set DJANGO_SETTINGS_MODULE=config.settings.test_postgres
  python manage.py test tests.test_stage5_concurrency_postgres -v 2

Без RINGOO_TEST_POSTGRES модуль skip — на SQLite concurrency не считается доказанной.
Не указывать production DATABASE_URL.
"""

from __future__ import annotations

import os
import threading
import unittest
from decimal import Decimal

from django.db import connection, connections
from django.test import TransactionTestCase, override_settings
from rest_framework.test import APIClient

from apps.orders.models import Order
from apps.orders.services import cancel_order_and_release_stock
from apps.products.models import Category, Product
from apps.stores.models import Stock, Store
from integrations.onec.orders import INTERNAL_WAREHOUSE_SLUG


def _require_postgres():
    if os.getenv("RINGOO_TEST_POSTGRES", "").strip().lower() not in ("1", "true", "yes"):
        raise unittest.SkipTest("Set RINGOO_TEST_POSTGRES=1 + config.settings.test_postgres")
    if connection.vendor != "postgresql":
        raise unittest.SkipTest("Requires PostgreSQL, got %s" % connection.vendor)


def _catalog(*, vat_qty: int, tech_qty: int):
    n = Category.objects.count()
    cat = Category.objects.create(title="C", slug=f"pg5-c-{n}")
    product = Product.objects.create(
        title="P",
        slug=f"pg5-p-{n}",
        price=Decimal("1000.00"),
        category=cat,
        is_active=True,
        is_serial=False,
    )
    # Сценарий требует именно точки vatutina-33 и склада tech-sklad (очередь pickup_source_priority.json):
    # на свежей БД их создают миграции stores.0003/0008 — берём их, а не точки с суффиксом.
    vatutina, _ = Store.objects.update_or_create(
        slug="vatutina-33",
        defaults={"name": "Ватутина", "city": "c", "address": "a", "is_active": True, "is_warehouse": False},
    )
    tech, _ = Store.objects.update_or_create(
        slug=INTERNAL_WAREHOUSE_SLUG,
        defaults={"name": "Склад", "city": "c", "address": "w", "is_active": True, "is_warehouse": True},
    )
    if vat_qty:
        Stock.objects.create(product=product, store=vatutina, quantity=vat_qty, reserved_quantity=0)
    if tech_qty:
        Stock.objects.create(product=product, store=tech, quantity=tech_qty, reserved_quantity=0)
    return product, vatutina, tech


def _payload(store, product, qty=1):
    return {
        "from_cart": False,
        "full_name": "Buyer",
        "phone": "+79001234567",
        "delivery_type": "pickup",
        "delivery_address": {},
        "store": str(store.id),
        "payment_type": "cash",
        "items": [{"product_id": str(product.id), "quantity": qty}],
        "total_amount": str(Decimal("1000.00") * qty),
        "delivery_cost": "0",
        "bonus_used": "0",
        "consent_personal_data": True,
        "consent_offer": True,
        "consent_marketing": False,
    }


@override_settings(CELERY_TASK_ALWAYS_EAGER=True)
class Stage5ConcurrencyPostgresTests(TransactionTestCase):
    def setUp(self):
        _require_postgres()
        from tests.test_concurrency_postgres import _close_thread_connections

        self.addCleanup(_close_thread_connections)

    def test_a_two_buyers_last_unit(self):
        product, vatutina, tech = _catalog(vat_qty=0, tech_qty=1)
        results: list[int] = []

        def buy():
            connections.close_all()
            client = APIClient()
            resp = client.post("/api/v1/orders/", _payload(vatutina, product), format="json")
            results.append(resp.status_code)

        t1 = threading.Thread(target=buy)
        t2 = threading.Thread(target=buy)
        t1.start()
        t2.start()
        t1.join()
        t2.join()
        self.assertEqual(sorted(results), [201, 400])
        self.assertEqual(Order.objects.count(), 1)
        tech_stock = Stock.objects.get(product=product, store=tech)
        self.assertEqual(tech_stock.reserved_quantity, 1)
        self.assertGreaterEqual(tech_stock.quantity - tech_stock.reserved_quantity, 0)

    def test_b_two_buyers_need_three_of_five(self):
        product, vatutina, tech = _catalog(vat_qty=0, tech_qty=5)
        results: list[int] = []

        def buy():
            connections.close_all()
            client = APIClient()
            resp = client.post(
                "/api/v1/orders/",
                _payload(vatutina, product, qty=3),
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
        tech_stock = Stock.objects.get(product=product, store=tech)
        self.assertEqual(tech_stock.reserved_quantity, 3)
        self.assertEqual(tech_stock.available_quantity, 2)

    def test_c_split_two_buyers_need_five(self):
        product, vatutina, tech = _catalog(vat_qty=2, tech_qty=3)
        results: list[int] = []

        def buy():
            connections.close_all()
            client = APIClient()
            resp = client.post(
                "/api/v1/orders/",
                _payload(vatutina, product, qty=5),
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
        vat = Stock.objects.get(product=product, store=vatutina)
        wh = Stock.objects.get(product=product, store=tech)
        self.assertEqual(vat.reserved_quantity, 2)
        self.assertEqual(wh.reserved_quantity, 3)
        self.assertEqual(vat.available_quantity, 0)
        self.assertEqual(wh.available_quantity, 0)

    def test_d_cancel_then_parallel_reacquire(self):
        product, vatutina, tech = _catalog(vat_qty=0, tech_qty=1)
        client = APIClient()
        resp = client.post("/api/v1/orders/", _payload(vatutina, product), format="json")
        self.assertEqual(resp.status_code, 201)
        order = Order.objects.get(pk=resp.json()["id"])
        results: list[str] = []

        def cancel():
            connections.close_all()
            try:
                cancel_order_and_release_stock(Order.objects.get(pk=order.pk), reason="pg_cancel")
                results.append("cancel_ok")
            except Exception as exc:  # noqa: BLE001
                results.append(f"cancel_err:{exc}")

        def buy():
            connections.close_all()
            c = APIClient()
            r = c.post("/api/v1/orders/", _payload(vatutina, product), format="json")
            results.append(f"buy:{r.status_code}")

        # Сначала отмена, затем конкурирующая покупка после короткого пересечения.
        t1 = threading.Thread(target=cancel)
        t2 = threading.Thread(target=buy)
        t1.start()
        t2.start()
        t1.join()
        t2.join()
        self.assertTrue(any(x.startswith("cancel_ok") for x in results))
        tech_stock = Stock.objects.get(product=product, store=tech)
        self.assertGreaterEqual(tech_stock.available_quantity, 0)
        self.assertLessEqual(tech_stock.reserved_quantity, tech_stock.quantity)
        # Итого не больше одной живой резервации единицы.
        active = Order.objects.exclude(
            status=Order.STATUS_CLOSED, closure_result=Order.CLOSURE_CANCELLED
        ).count()
        # После cancel: либо 0 активных + buy 201 → 1, либо buy 400 пока cancel не сработал.
        self.assertIn(active, (0, 1))
