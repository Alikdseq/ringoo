"""Параллельная выдача номеров заказов — только PostgreSQL."""

from __future__ import annotations

import os
import threading
from decimal import Decimal

from django.db import connection, connections
from django.test import TransactionTestCase

import pytest

from apps.orders.models import Order
from apps.stores.models import Store

pytestmark = pytest.mark.skipif(
    os.getenv("RINGOO_TEST_POSTGRES", "").strip().lower() not in ("1", "true", "yes"),
    reason="Set RINGOO_TEST_POSTGRES=1 + config.settings.test_postgres",
)


class OrderNumberConcurrencyTests(TransactionTestCase):
    def setUp(self):
        self.store = Store.objects.create(
            name="М", slug="num-pg", address="А", city="Москва", is_active=True
        )

    def test_parallel_creates_do_not_duplicate_numbers(self):
        if connection.vendor != "postgresql":
            self.skipTest("PostgreSQL only")
        numbers: list[str] = []
        errors: list[BaseException] = []
        lock = threading.Lock()

        def create_one():
            try:
                order = Order.objects.create(
                    full_name="Иван",
                    phone="+79991234567",
                    delivery_type=Order.DELIVERY_PICKUP,
                    store=self.store,
                    payment_type=Order.PAYMENT_CASH,
                    total_amount=Decimal("100.00"),
                )
                with lock:
                    numbers.append(order.order_number)
            except BaseException as exc:  # noqa: BLE001 — собрать ошибку потока
                with lock:
                    errors.append(exc)
            finally:
                connections.close_all()

        threads = [threading.Thread(target=create_one) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        self.assertEqual(errors, [])
        self.assertEqual(len(numbers), 8)
        self.assertEqual(len(set(numbers)), 8)
        suffixes = sorted(int(n.split("-", 1)[1]) for n in numbers)
        self.assertEqual(suffixes, list(range(1, 9)))
        self.assertEqual(Order.objects.count(), 8)
