"""
Конкурентное создание второго фискального чека — только PostgreSQL.

SQLite не доказывает блокировки select_for_update и unique-ограничения.
"""

from __future__ import annotations

import os
import threading
import unittest
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.db import connection, connections
from django.test import TransactionTestCase, override_settings
from rest_framework.test import APIClient

from apps.orders.models import Order, OrderItem
from apps.payments.models import Payment, SettlementReceipt
from apps.payments.settlement import ensure_settlement_receipt_operation, send_settlement_receipt
from apps.payments.yookassa_receipt import build_payment_receipt
from apps.products.models import Category, Product
from apps.stores.models import Stock, Store
from integrations.yookassa.client import YooKassaError

YK = dict(
    YOOKASSA_ENABLED=True,
    YOOKASSA_TEST_MODE=True,
    YOOKASSA_SHOP_ID="shop-test",
    YOOKASSA_SECRET_KEY="test_secret_key_value",
    YOOKASSA_API_URL="https://api.yookassa.ru/v3",
    YOOKASSA_RECEIPTS_ENABLED=True,
    YOOKASSA_RECEIPT_VAT_CODE="7",
    YOOKASSA_RECEIPT_SETTLEMENT_VAT_CODE="7",
    YOOKASSA_RECEIPT_PAYMENT_MODE="full_prepayment",
    YOOKASSA_RECEIPT_PAYMENT_SUBJECT="commodity",
    YOOKASSA_RECEIPT_MEASURE="piece",
    ONE_C_INCOMING_TOKEN="test-onec-inbound-token-32chars-xx",
)

URL = "/api/v1/integrations/1c/orders/status/"


def _require_postgres():
    if os.getenv("RINGOO_TEST_POSTGRES", "").strip().lower() not in ("1", "true", "yes"):
        raise unittest.SkipTest("Set RINGOO_TEST_POSTGRES=1 + config.settings.test_postgres")
    if connection.vendor != "postgresql":
        raise unittest.SkipTest("Requires PostgreSQL, got %s" % connection.vendor)


def _close_thread_connections():
    if connection.vendor != "postgresql":
        return
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            "WHERE datname = current_database() AND pid <> pg_backend_pid()"
        )


def _paid_ready_order():
    n = Category.objects.count()
    cat = Category.objects.create(title="C", slug=f"scp-{n}")
    product = Product.objects.create(
        title="Phone",
        slug=f"spp-{n}",
        price=Decimal("1000.00"),
        category=cat,
        is_active=True,
    )
    store = Store.objects.create(
        name="S",
        slug=f"sps-{n}",
        address="a",
        city="c",
        onec_warehouse_id="bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
    )
    Stock.objects.create(product=product, store=store, quantity=10, reserved_quantity=1)
    order = Order.objects.create(
        full_name="Иван Иванов",
        phone="79001112233",
        email="buyer@example.com",
        delivery_type=Order.DELIVERY_PICKUP,
        store=store,
        payment_type=Order.PAYMENT_ONLINE,
        payment_status=Order.PAYMENT_STATUS_PAID,
        status=Order.STATUS_READY,
        total_amount=Decimal("1000.00"),
        consent_personal_data=True,
    )
    OrderItem.objects.create(
        order=order,
        product=product,
        product_title="Phone",
        quantity=1,
        price=Decimal("1000.00"),
        item_total=Decimal("1000.00"),
        source_store=store,
    )
    first = build_payment_receipt(order, order.total_amount)
    payment = Payment.objects.create(
        order=order,
        provider=Payment.PROVIDER_YOOKASSA,
        status=Payment.STATUS_PAID,
        amount=order.total_amount,
        amount_kopecks=100000,
        currency="RUB",
        merchant_order_number=f"scp-{Payment.objects.count()}",
        yookassa_payment_id=f"yk-scp-{Payment.objects.count()}",
        receipt_snapshot=first,
        receipt_registration="succeeded",
        yookassa_receipt_id=f"rt-first-{Payment.objects.count()}",
    )
    return order, payment


def _remote(payment, status="succeeded"):
    return {
        "id": "rt-settle-pg-1",
        "type": "payment",
        "payment_id": payment.yookassa_payment_id,
        "status": status,
        "items": [{"payment_mode": "full_payment"}],
        "settlements": [{"type": "prepayment", "amount": {"value": "1000.00", "currency": "RUB"}}],
    }


def _run_concurrent(workers, *, timeout=30):
    barrier = threading.Barrier(len(workers), timeout=10)
    errors: list[BaseException] = []
    started = threading.Event()

    def wrap(fn):
        def inner():
            try:
                connections.close_all()
                barrier.wait()
                started.set()
                fn()
            except BaseException as exc:  # noqa: BLE001
                errors.append(exc)
            finally:
                connections.close_all()

        return inner

    threads = [threading.Thread(target=wrap(fn)) for fn in workers]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout)
    alive = [thread for thread in threads if thread.is_alive()]
    return errors, alive, started.is_set()


@override_settings(**YK)
class SettlementReceiptPostgresConcurrencyTests(TransactionTestCase):
    def setUp(self):
        _require_postgres()
        self.addCleanup(_close_thread_connections)

    def _complete_payload(self, order, event_id):
        return {
            "event_id": event_id,
            "order_number": order.order_number,
            "status": "closed",
            "result": "completed",
        }

    def test_concurrent_closed_completed_creates_one_settlement_receipt(self):
        order, payment = _paid_ready_order()
        api = MagicMock()
        create_calls: list[str] = []
        call_lock = threading.Lock()
        post_started = threading.Event()
        release_post = threading.Event()

        def create_receipt(*, body, idempotence_key):
            with call_lock:
                create_calls.append(idempotence_key)
            post_started.set()
            # Пока первый POST ещё не завершён, второй исполнитель должен увидеть sending.
            release_post.wait(10)
            return _remote(payment)

        api.create_receipt.side_effect = create_receipt
        api.list_receipts.return_value = {"items": []}
        api.get_receipt.return_value = {}
        outcomes: list[int] = []

        def make_worker(event_id):
            def worker():
                client = APIClient()
                response = client.post(
                    URL,
                    self._complete_payload(order, event_id),
                    format="json",
                    HTTP_X_ONEC_TOKEN=YK["ONE_C_INCOMING_TOKEN"],
                )
                outcomes.append(response.status_code)

            return worker

        with patch("apps.payments.settlement.YooKassaClient", return_value=api):
            def _release_when_posted():
                post_started.wait(15)
                release_post.set()

            releaser = threading.Thread(target=_release_when_posted)
            releaser.start()
            errors, alive, started = _run_concurrent(
                [make_worker("pg-done-a"), make_worker("pg-done-b")]
            )
            release_post.set()
            releaser.join(5)

        self.assertTrue(started)
        self.assertEqual(alive, [])
        self.assertEqual(errors, [])
        self.assertEqual(len(outcomes), 2)
        self.assertTrue(all(code in (200, 409) for code in outcomes))
        self.assertIn(200, outcomes)

        order.refresh_from_db()
        payment.refresh_from_db()
        receipts = list(SettlementReceipt.objects.filter(order=order))
        self.assertEqual(len(receipts), 1)
        receipt = receipts[0]
        self.assertEqual(receipt.payment_id, payment.pk)
        self.assertTrue(receipt.idempotence_key)
        self.assertEqual(SettlementReceipt.objects.filter(idempotence_key=receipt.idempotence_key).count(), 1)
        self.assertEqual(len(create_calls), 1)
        self.assertEqual(create_calls[0], receipt.idempotence_key)
        self.assertEqual(len(set(create_calls)), len(create_calls))
        self.assertEqual(Payment.objects.filter(order=order).count(), 1)
        self.assertEqual(payment.status, Payment.STATUS_PAID)
        self.assertEqual(order.status, Order.STATUS_CLOSED)
        self.assertEqual(order.closure_result, Order.CLOSURE_COMPLETED)
        self.assertEqual(order.payment_status, Order.PAYMENT_STATUS_PAID)

        # Повтор после завершения не создаёт новый чек и новый ключ.
        with patch("apps.payments.settlement.YooKassaClient", return_value=api):
            send_settlement_receipt(str(receipt.pk), client=api)
            again = ensure_settlement_receipt_operation(order, onec_event_id="pg-done-retry")
        receipt.refresh_from_db()
        self.assertEqual(again.pk, receipt.pk)
        self.assertEqual(SettlementReceipt.objects.filter(order=order).count(), 1)
        self.assertEqual(again.idempotence_key, receipt.idempotence_key)
        self.assertLessEqual(api.create_receipt.call_count, 1)
        self.assertEqual(Payment.objects.filter(order=order).count(), 1)

    def test_concurrent_ambiguous_retry_reconciles_without_new_key(self):
        order, payment = _paid_ready_order()
        Order.objects.filter(pk=order.pk).update(
            status=Order.STATUS_CLOSED,
            closure_result=Order.CLOSURE_COMPLETED,
        )
        order.refresh_from_db()
        setup_api = MagicMock()
        setup_api.create_receipt.side_effect = YooKassaError(
            "setup must not open a real receipt request",
            code="yookassa_unreachable",
        )
        setup_api.list_receipts.return_value = {"items": []}
        with patch("apps.payments.settlement.YooKassaClient", return_value=setup_api):
            receipt = ensure_settlement_receipt_operation(order, onec_event_id="pg-amb-setup")
        self.assertIsNotNone(receipt)
        key = receipt.idempotence_key
        SettlementReceipt.objects.filter(pk=receipt.pk).update(
            status=SettlementReceipt.STATUS_PENDING,
            ambiguous=True,
            attempts=1,
            next_attempt_at=None,
            yookassa_receipt_id="",
        )

        api = MagicMock()
        api.list_receipts.return_value = {"items": [_remote(payment, status="succeeded")]}
        api.get_receipt.return_value = _remote(payment, status="succeeded")
        api.create_receipt.side_effect = YooKassaError(
            "must not create a second receipt",
            code="yookassa_unreachable",
        )

        def worker():
            send_settlement_receipt(str(receipt.pk), client=api)

        errors, alive, started = _run_concurrent([worker, worker])
        self.assertTrue(started)
        self.assertEqual(alive, [])
        self.assertEqual(errors, [])

        receipt.refresh_from_db()
        payment.refresh_from_db()
        order.refresh_from_db()
        self.assertEqual(SettlementReceipt.objects.filter(order=order).count(), 1)
        self.assertEqual(receipt.idempotence_key, key)
        self.assertEqual(receipt.yookassa_receipt_id, "rt-settle-pg-1")
        self.assertEqual(receipt.status, SettlementReceipt.STATUS_SUCCEEDED)
        self.assertEqual(api.create_receipt.call_count, 0)
        self.assertGreaterEqual(api.list_receipts.call_count, 1)
        self.assertEqual(Payment.objects.filter(order=order).count(), 1)
        self.assertEqual(payment.status, Payment.STATUS_PAID)
        self.assertEqual(order.closure_result, Order.CLOSURE_COMPLETED)

        send_settlement_receipt(str(receipt.pk), client=api)
        receipt.refresh_from_db()
        self.assertEqual(receipt.idempotence_key, key)
        self.assertEqual(api.create_receipt.call_count, 0)
        self.assertEqual(SettlementReceipt.objects.filter(order=order).count(), 1)
