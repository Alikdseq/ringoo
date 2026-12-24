"""
Конкурентное списание при выдаче и снимок остатков 1С — только PostgreSQL.

  set RINGOO_TEST_POSTGRES=1
  set DATABASE_URL=postgres://USER:PASS@127.0.0.1:5432/ringoo_test
  python manage.py test tests.test_onec_stock_lifecycle_postgres --settings=config.settings.test_postgres
"""

from __future__ import annotations

import os
import threading
import time
import unittest
import uuid
from datetime import timedelta
from decimal import Decimal

from django.db import connection, connections, transaction
from django.test import TransactionTestCase
from django.utils import timezone

from apps.orders.models import Order, OrderItem
from apps.orders.services.transitions import transition_order_status
from apps.products.models import Category, Product
from apps.stores import stock_ops
from apps.stores.models import Stock, StockMovement, Store
from integrations.onec.orders import CHECKOUT_RESERVE_REASON, link_checkout_reservation


def _require_postgres():
    if os.getenv("RINGOO_TEST_POSTGRES", "").strip().lower() not in ("1", "true", "yes"):
        raise unittest.SkipTest("Set RINGOO_TEST_POSTGRES=1 + config.settings.test_postgres")
    if connection.vendor != "postgresql":
        raise unittest.SkipTest("Requires PostgreSQL, got %s" % connection.vendor)


def _run_threads(*targets):
    errors: list[BaseException] = []

    def wrap(fn):
        def run():
            try:
                fn()
            except BaseException as exc:  # noqa: BLE001
                errors.append(exc)
            finally:
                connections.close_all()

        return run

    threads = [threading.Thread(target=wrap(fn)) for fn in targets]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    return errors


class StockLifecyclePostgresTests(TransactionTestCase):
    def setUp(self):
        _require_postgres()
        n = uuid.uuid4().hex[:8]
        self.pickup = Store.objects.create(name="A", slug=f"pg-lc-a-{n}", address="a", city="c")
        self.source = Store.objects.create(name="B", slug=f"pg-lc-b-{n}", address="b", city="c")
        cat = Category.objects.create(title="C", slug=f"pg-lc-cat-{n}")
        self.product = Product.objects.create(title="P", slug=f"pg-lc-p-{n}", price=Decimal("100"), category=cat)
        Stock.objects.create(product=self.product, store=self.source, quantity=5, onec_series_id="")

    def _order(self, qty=1):
        order = Order.objects.create(
            order_number=f"ORD-PG-{uuid.uuid4().hex[:10]}",
            full_name="T",
            phone="+79000000000",
            delivery_type=Order.DELIVERY_PICKUP,
            store=self.pickup,
            payment_type=Order.PAYMENT_CASH,
            status=Order.STATUS_READY,
            total_amount=Decimal("100") * qty,
            consent_personal_data=True,
        )
        item = OrderItem.objects.create(
            order=order,
            product=self.product,
            product_title="P",
            quantity=qty,
            price=Decimal("100"),
            item_total=Decimal("100") * qty,
            source_store=self.source,
        )
        key = f"reserve:checkout:{uuid.uuid4().hex}"
        assert stock_ops.reserve_at_store(
            self.product.pk, self.source.pk, qty, idempotency_key=key, reason=CHECKOUT_RESERVE_REASON
        )
        link_checkout_reservation(order, item, key)
        return order

    def _row(self):
        s = Stock.objects.get(product=self.product, store=self.source)
        return (s.quantity, s.reserved_quantity)

    def _complete(self, order_pk):
        def run():
            transition_order_status(Order.objects.get(pk=order_pk), "completed", reason="onec_inbound")

        return run

    def test_parallel_completion_of_orders_sharing_one_stock_row(self):
        orders = [self._order() for _ in range(3)]
        self.assertEqual(self._row(), (5, 3))
        errors = _run_threads(*(self._complete(o.pk) for o in orders))
        self.assertEqual(errors, [])
        self.assertEqual(self._row(), (2, 0))
        self.assertEqual(StockMovement.objects.filter(operation=StockMovement.OP_DEDUCTION).count(), 3)

    def test_parallel_completion_of_the_same_order_deducts_once(self):
        order = self._order(qty=2)
        errors = _run_threads(*(self._complete(order.pk) for _ in range(4)))
        self.assertEqual(errors, [])
        self.assertEqual(self._row(), (3, 0))
        self.assertEqual(
            StockMovement.objects.filter(operation=StockMovement.OP_DEDUCTION, order=order).count(), 1
        )

    def test_parallel_cancel_of_completed_order_restocks_once(self):
        from integrations.onec.inbound import process_inbound_order_event

        order = self._order(qty=2)
        self._complete(order.pk)()
        self.assertEqual(self._row(), (3, 0))

        def cancel(event_id):
            def run():
                process_inbound_order_event(
                    {"order_number": order.order_number, "status": "closed", "result": "cancelled", "event_id": event_id}
                )

            return run

        errors = _run_threads(*(cancel(f"pg-cancel-{i}") for i in range(4)), cancel("pg-cancel-0"))
        self.assertEqual(errors, [])
        self.assertEqual(self._row(), (5, 0))
        self.assertEqual(StockMovement.objects.filter(operation=StockMovement.OP_RESTOCK, order=order).count(), 1)
        order.refresh_from_db()
        self.assertTrue(order.is_cancelled())

    def _reserve(self, qty=1):
        return stock_ops.reserve_at_store(
            self.product.pk, self.source.pk, qty, idempotency_key=f"reserve:checkout:{uuid.uuid4().hex}"
        )

    def test_reserve_waiting_for_snapshot_lands_on_onec_quantity(self):
        """Снимок держит строку; резерв ждёт коммита и ложится поверх физического остатка 1С."""
        self._reserve(3)
        applied = threading.Event()
        results = []

        def snapshot_slowly():
            with transaction.atomic():
                stock_ops.apply_onec_stock_upserts_batch(
                    [stock_ops.OnecStockUpsertItem(self.product.pk, self.source.pk, "", "", 10)],
                    run_id=f"pg-{uuid.uuid4().hex}",
                    snapshot_as_of=timezone.now(),
                )
                applied.set()
                time.sleep(1.0)

        def reserve():
            applied.wait(5)
            results.append(self._reserve(7))

        errors = _run_threads(snapshot_slowly, reserve)
        self.assertEqual(errors, [])
        self.assertEqual(results, [True])
        self.assertEqual(self._row(), (10, 10))
        self.assertFalse(self._reserve(1))

    def test_snapshot_waiting_for_reserve_keeps_it(self):
        """Резерв держит строку; снимок ждёт и не трогает reserved_quantity."""
        started = threading.Event()

        def reserve_slowly():
            with transaction.atomic():
                assert self._reserve(2)
                started.set()
                time.sleep(1.0)

        def snapshot():
            started.wait(5)
            stock_ops.apply_onec_stock_upserts_batch(
                [stock_ops.OnecStockUpsertItem(self.product.pk, self.source.pk, "", "", 10)],
                run_id=f"pg-{uuid.uuid4().hex}",
                snapshot_as_of=timezone.now(),
            )

        errors = _run_threads(reserve_slowly, snapshot)
        self.assertEqual(errors, [])
        self.assertEqual(self._row(), (10, 2))

    def test_last_available_unit_with_existing_reserves(self):
        self._reserve(4)
        results = []
        errors = _run_threads(*(lambda: results.append(self._reserve(1)) for _ in range(2)))
        self.assertEqual(errors, [])
        self.assertEqual(sorted(results), [False, True])
        self.assertEqual(self._row(), (5, 5))

    def test_snapshot_waiting_for_completion_subtracts_it(self):
        """Выдача держит строку; снимок (до продажи) ждёт и вычитает свежее списание."""
        order = self._order()
        as_of = timezone.now() - timedelta(seconds=1)
        started = threading.Event()

        def complete_slowly():
            with transaction.atomic():
                transition_order_status(Order.objects.get(pk=order.pk), "completed", reason="onec_inbound")
                started.set()
                time.sleep(1.0)

        def snapshot():
            started.wait(5)
            stock_ops.apply_onec_stock_upserts_batch(
                [stock_ops.OnecStockUpsertItem(self.product.pk, self.source.pk, "", "", 5)],
                run_id=f"pg-{uuid.uuid4().hex}",
                snapshot_as_of=as_of,
            )

        errors = _run_threads(complete_slowly, snapshot)
        self.assertEqual(errors, [])
        self.assertEqual(self._row(), (4, 0))

    def test_completion_waiting_for_snapshot_deducts_from_new_value(self):
        """Снимок держит строку; выдача ждёт коммита и списывает от значения 1С."""
        order = self._order()
        applied = threading.Event()

        def snapshot_slowly():
            with transaction.atomic():
                stock_ops.apply_onec_stock_upserts_batch(
                    [stock_ops.OnecStockUpsertItem(self.product.pk, self.source.pk, "", "", 7)],
                    run_id=f"pg-{uuid.uuid4().hex}",
                    snapshot_as_of=timezone.now(),
                )
                applied.set()
                time.sleep(1.0)

        def complete():
            applied.wait(5)
            transition_order_status(Order.objects.get(pk=order.pk), "completed", reason="onec_inbound")

        errors = _run_threads(snapshot_slowly, complete)
        self.assertEqual(errors, [])
        self.assertEqual(self._row(), (6, 0))
