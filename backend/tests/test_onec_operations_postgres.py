"""
Журнал операций 1С (OneCOperation) под реальной конкуренцией — только PostgreSQL.

На SQLite select_for_update/skip_locked — no-op, поэтому эти сценарии там не доказывают
ничего. Запуск на изолированной тестовой БД (НЕ production):

  set RINGOO_TEST_POSTGRES=1
  set DATABASE_URL=postgres://USER:PASS@127.0.0.1:5432/ringoo_test
  set DJANGO_SETTINGS_MODULE=config.settings.test_postgres
  python manage.py test tests.test_onec_operations_postgres -v 2

Настоящая 1С не вызывается: транспорт OneCClient подменён FakeOneC.
"""

from __future__ import annotations

import os
import threading
import time
import unittest
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import connection, connections
from django.test import TransactionTestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

import pytest

from apps.orders.models import OneCOperation, Order, OrderItem
from apps.orders.services import cancel_order_and_release_stock
from apps.products.models import Category, Product
from apps.stores.models import Stock, Store
from apps.users.models import UserProfile
from integrations.onec import operations
from integrations.onec.client import OneCClient
from integrations.onec.inbound import process_inbound_order_event
from integrations.onec.orders import reconcile_onec_orders, schedule_order_sync
from tests.test_onec_stage2_automation import STAGE2_SETTINGS, WH, FakeOneC

User = get_user_model()

pytestmark = pytest.mark.skipif(
    os.getenv("RINGOO_TEST_POSTGRES", "").strip().lower() not in ("1", "true", "yes"),
    reason="Set RINGOO_TEST_POSTGRES=1 + config.settings.test_postgres",
)

WAIT = 15  # секунд: страховка от зависания потока при ошибке в тесте


def _require_postgres():
    if os.getenv("RINGOO_TEST_POSTGRES", "").strip().lower() not in ("1", "true", "yes"):
        raise unittest.SkipTest("Set RINGOO_TEST_POSTGRES=1 + config.settings.test_postgres")
    if connection.vendor != "postgresql":
        raise unittest.SkipTest("Requires PostgreSQL, got %s" % connection.vendor)


def _run_threads(*targets):
    """Запускает функции в отдельных потоках (своё соединение с БД); возвращает (результаты, ошибки)."""
    results: dict[int, object] = {}
    errors: list[BaseException] = []

    def wrap(i, fn):
        try:
            results[i] = fn()
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)
        finally:
            connections.close_all()

    threads = [threading.Thread(target=wrap, args=(i, fn)) for i, fn in enumerate(targets)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(WAIT * 2)
    assert not any(t.is_alive() for t in threads), "поток завис (возможна взаимная блокировка)"
    return results, errors


def _inbound(order, *, status, result=None, event_id):
    data = {"event_id": event_id, "order_number": order.order_number, "status": status}
    if result:
        data["result"] = result
    return process_inbound_order_event(data)


@override_settings(**STAGE2_SETTINGS)
class OneCOperationsPostgresTests(TransactionTestCase):
    def setUp(self):
        _require_postgres()
        cache.clear()
        self.fake = FakeOneC()
        self._fake_lock = threading.Lock()
        transport = patch.object(OneCClient, "_http_open", autospec=True, side_effect=self._open)
        transport.start()
        self.addCleanup(transport.stop)
        # Отправку после commit выполняет тест/диспетчер явно (иначе eager Celery путает сценарий).
        no_async = patch.object(operations, "dispatch_operation_async", lambda op_id: None)
        no_async.start()
        self.addCleanup(no_async.stop)

        cat = Category.objects.create(title="C", slug="pg-op-c")
        self.store = Store.objects.create(name="S", slug="pg-op-s", address="a", city="c", onec_warehouse_id=WH)
        self.product = Product.objects.create(
            title="P", slug="pg-op-p", category=cat, price=Decimal("1000.00"), onec_code="00-00000031", is_active=True
        )
        self.stock = Stock.objects.create(
            product=self.product, store=self.store, quantity=100, reserved_quantity=0, onec_series_id=""
        )
        self.user = User.objects.create_user(phone="79005550011", password="pass12345")
        UserProfile.objects.create(user=self.user, first_name="Пётр", last_name="Петров")
        self.user.onec_partner_id = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
        self.user.save(update_fields=["onec_partner_id"])

    hook = None

    def _open(self, client, request):
        # Задержки сценария (hook) — вне блокировки фейка; состояние «1С» меняется под ней.
        hook = self.hook
        if hook is not None:
            hook(request.full_url)
        with self._fake_lock:
            return self.fake.open(client, request)

    # --- фикстуры ---

    def _order(self, *, qty=1):
        order = Order.objects.create(
            user=self.user,
            full_name="Петров Пётр",
            phone="+79005550011",
            delivery_type=Order.DELIVERY_PICKUP,
            store=self.store,
            payment_type=Order.PAYMENT_CASH,
            payment_status=Order.PAYMENT_STATUS_UNPAID,
            total_amount=Decimal("1000.00") * qty,
            status=Order.STATUS_NEW,
            consent_personal_data=True,
        )
        OrderItem.objects.create(
            order=order,
            product=self.product,
            product_title="P",
            quantity=qty,
            price=Decimal("1000.00"),
            item_total=Decimal("1000.00") * qty,
            onec_product_code="00-00000031",
            source_store=self.store,
        )
        Stock.objects.filter(pk=self.stock.pk).update(reserved_quantity=self.stock.reserved_quantity + qty)
        self.stock.refresh_from_db()
        return order

    def _scheduled(self, order):
        schedule_order_sync(Order.objects.get(pk=order.pk), paid=False)
        return OneCOperation.objects.get(order=order, kind=OneCOperation.KIND_CREATE_ORDER)

    def _synced(self, order):
        op = self._scheduled(order)
        self.assertTrue(operations.process_operation(op.pk).get("ok"))
        return op

    def _drain(self, rounds=4):
        for _ in range(rounds):
            OneCOperation.objects.filter(status__in=OneCOperation.ACTIVE_STATUSES).update(next_attempt_at=None)
            operations.dispatch_due_operations()

    def _cancel_op(self, order):
        return OneCOperation.objects.get(order=order, kind=OneCOperation.KIND_CANCEL_ORDER)

    # 1. Два воркера одновременно берут одну операцию

    def test_two_workers_acquire_same_operation_once(self):
        ops = [self._scheduled(self._order()) for _ in range(5)]
        self.hook = lambda url: time.sleep(0.3)
        for op in ops:
            barrier = threading.Barrier(2)

            def worker(pk=op.pk, b=barrier):
                b.wait(WAIT)
                return operations.process_operation(pk)

            results, errors = _run_threads(worker, worker)
            self.assertEqual(errors, [])
            sent = [o for o in results.values() if not o.get("skipped")]
            lost = [o for o in results.values() if o.get("skipped")]
            self.assertEqual(len(sent), 1, results)
            self.assertTrue(sent[0].get("ok"), sent[0])
            self.assertEqual(lost[0].get("reason"), "busy", lost[0])
            op.refresh_from_db()
            self.assertEqual((op.status, op.attempts), (OneCOperation.STATUS_SUCCEEDED, 1))
        self.hook = None
        self.assertEqual(len(self.fake.calls_to("orders")), 5)
        self.assertEqual(len(self.fake.documents), 5)

    def test_skip_locked_does_not_wait_for_locked_operation(self):
        from django.db import transaction

        op = self._scheduled(self._order())
        locked, released = threading.Event(), threading.Event()

        def holder():
            with transaction.atomic():
                OneCOperation.objects.select_for_update().get(pk=op.pk)
                locked.set()
                released.wait(WAIT)

        def contender():
            locked.wait(WAIT)
            started = time.monotonic()
            try:
                return operations._acquire(op.pk), time.monotonic() - started
            finally:
                released.set()

        results, errors = _run_threads(holder, contender)
        self.assertEqual(errors, [])
        (acquired, reason), elapsed = results[1]
        self.assertIsNone(acquired)
        self.assertEqual(reason, "busy")
        self.assertLess(elapsed, 2.0)
        self.assertEqual(OneCOperation.objects.get(pk=op.pk).status, OneCOperation.STATUS_PENDING)

    # 2. Создание и отмена параллельно (порядок блокировок Order → OneCOperation)

    def test_create_and_cancel_in_parallel_without_deadlock(self):
        orders = [self._order() for _ in range(12)]
        for i, order in enumerate(orders):
            op = self._scheduled(order)
            barrier = threading.Barrier(2)

            def create(pk=op.pk, b=barrier):
                b.wait(WAIT)
                return operations.process_operation(pk)

            def cancel(oid=order.pk, b=barrier, delay=(i % 4) * 0.002):
                b.wait(WAIT)
                time.sleep(delay)
                return cancel_order_and_release_stock(Order.objects.get(pk=oid), reason="user_cancel")

            _results, errors = _run_threads(create, cancel)
            self.assertEqual(errors, [], f"order #{i}")
        self._drain()
        for order in orders:
            order.refresh_from_db()
            self.assertTrue(order.is_cancelled(), order.pk)
            self.assertEqual(order.cancel_request_status, Order.CANCEL_REQUEST_NONE)
            self.assertFalse(OneCOperation.objects.filter(order=order, status__in=OneCOperation.OPEN_STATUSES).exists())
        # Каждый документ, попавший в 1С, отменён ровно одним успешным cancel; дублей документов нет.
        self.assertTrue(all(doc["cancelled"] for doc in self.fake.documents.values()))
        self.assertLessEqual(len(self.fake.documents), len(orders))
        self.assertEqual(
            len({body["orderId"] for body in self.fake.calls_to("orders")}), len(self.fake.documents)
        )
        self.stock.refresh_from_db()
        self.assertEqual(self.stock.reserved_quantity, 0)

    # 3. Входящая выдача во время ожидающей отмены

    def test_fulfillment_arrives_while_cancel_request_is_in_flight(self):
        order = self._order()
        self._synced(order)
        cancel_order_and_release_stock(Order.objects.get(pk=order.pk), reason="user_cancel")
        cancel_op = self._cancel_op(order)
        in_http, inbound_done = threading.Event(), threading.Event()

        def slow_cancel(url):
            if url.endswith("/cancel"):
                in_http.set()
                inbound_done.wait(WAIT)

        self.hook = slow_cancel

        def worker():
            return operations.process_operation(cancel_op.pk)

        def onec_issued():
            in_http.wait(WAIT)
            try:
                return _inbound(order, status=Order.STATUS_CLOSED, result=Order.CLOSURE_COMPLETED, event_id="pg-issued")
            finally:
                inbound_done.set()

        results, errors = _run_threads(worker, onec_issued)
        self.hook = None
        self.assertEqual(errors, [])
        self.assertEqual(results[0].get("reason"), "lease_lost")
        order.refresh_from_db()
        self.assertTrue(order.is_fulfilled())
        self.assertEqual(order.cancel_request_status, Order.CANCEL_REQUEST_NONE)
        cancel_op.refresh_from_db()
        self.assertEqual((cancel_op.status, cancel_op.last_error_code), (OneCOperation.STATUS_SKIPPED, "order_fulfilled"))
        self._drain()
        self.assertEqual(len(self.fake.calls_to("cancel")), 1)
        order.refresh_from_db()
        self.assertTrue(order.is_fulfilled())

    def test_fulfillment_races_cancel_dispatch(self):
        for i in range(6):
            order = self._order()
            self._synced(order)
            cancel_order_and_release_stock(Order.objects.get(pk=order.pk), reason="user_cancel")
            barrier = threading.Barrier(2)

            def dispatch(b=barrier, pk=self._cancel_op(order).pk):
                b.wait(WAIT)
                return operations.process_operation(pk)

            def issued(b=barrier, o=order, n=i):
                b.wait(WAIT)
                try:
                    return _inbound(o, status=Order.STATUS_CLOSED, result=Order.CLOSURE_COMPLETED, event_id=f"pg-r{n}")
                except Exception as exc:  # 409: заказ уже отменён подтверждённой отменой
                    return exc

            _results, errors = _run_threads(dispatch, issued)
            self.assertEqual(errors, [])
            self._drain(rounds=2)
            order.refresh_from_db()
            op = self._cancel_op(order)
            if order.is_fulfilled():
                self.assertEqual(op.status, OneCOperation.STATUS_SKIPPED)
                self.assertEqual(order.cancel_request_status, Order.CANCEL_REQUEST_NONE)
            else:
                self.assertTrue(order.is_cancelled())
                self.assertEqual(op.status, OneCOperation.STATUS_SUCCEEDED)
                self.assertEqual(order.onec_sync_status, Order.ONEC_SYNC_CANCELLED)

    # 4. Запоздавший ответ создания после подтверждённой внешней отмены

    def test_late_create_response_after_external_cancel(self):
        order = self._order()
        op = self._scheduled(order)
        in_http, inbound_done = threading.Event(), threading.Event()

        def slow_create(url):
            if url.endswith("/orders"):
                in_http.set()
                inbound_done.wait(WAIT)

        self.hook = slow_create

        def worker():
            return operations.process_operation(op.pk)

        def onec_cancelled():
            in_http.wait(WAIT)
            try:
                return _inbound(order, status=Order.STATUS_CLOSED, result=Order.CLOSURE_CANCELLED, event_id="pg-cnl")
            finally:
                inbound_done.set()

        results, errors = _run_threads(worker, onec_cancelled)
        self.hook = None
        self.assertEqual(errors, [])
        self.assertEqual(results[0].get("reason"), "lease_lost")
        order.refresh_from_db()
        self.assertTrue(order.is_cancelled())
        self.assertEqual(order.onec_sync_status, Order.ONEC_SYNC_CANCELLED)
        self.assertEqual(order.onec_document_id or "", "")
        op.refresh_from_db()
        self.assertEqual((op.status, op.last_error_code), (OneCOperation.STATUS_SKIPPED, "cancelled_by_onec"))
        past = timezone.now() - timedelta(hours=2)
        Order.objects.filter(pk=order.pk).update(created_at=past, updated_at=past)
        with self.settings(ONE_C_RECONCILE_SINCE=(timezone.now() - timedelta(days=2)).isoformat()):
            self.assertEqual(reconcile_onec_orders(), {"create_ops_created": 0, "cancel_ops_created": 0})
        self._drain()
        self.assertEqual(len(self.fake.calls_to("orders")), 1)
        self.assertEqual(self.fake.calls_to("cancel"), [])
        self.stock.refresh_from_db()
        self.assertEqual(self.stock.reserved_quantity, 0)

    # 5. Удаление пользователя с операциями

    def test_delete_user_with_operations(self):
        from django.core.management import call_command

        order = self._order()
        create_op = self._synced(order)
        reg = operations.ensure_user_registration_operation(self.user)
        past = timezone.now() - timedelta(days=400)
        User.objects.filter(pk=self.user.pk).update(is_active=False, updated_at=past)
        call_command("cleanup_deactivated_users", "--execute", "--min-days=365", verbosity=0)
        self.assertFalse(User.objects.filter(pk=self.user.pk).exists())
        reg.refresh_from_db()
        create_op.refresh_from_db()
        self.assertIsNone(reg.user_id)
        self.assertEqual(create_op.status, OneCOperation.STATUS_SUCCEEDED)
        self.assertEqual(Order.objects.get(pk=order.pk).user_id, None)
        outcome = operations.process_operation(reg.pk)
        reg.refresh_from_db()
        self.assertEqual(outcome.get("code"), "subject_deleted", outcome)
        self.assertEqual((reg.status, reg.last_error_code), (OneCOperation.STATUS_SKIPPED, "subject_deleted"))
        self.assertEqual(self.fake.calls_to("registrate"), [])

    # 6. Повторная отмена во время ожидания

    def test_parallel_repeat_cancel_requests(self):
        order = self._order()
        self._synced(order)
        barrier = threading.Barrier(3)

        def post():
            api = APIClient()
            api.force_authenticate(user=User.objects.get(pk=self.user.pk))
            barrier.wait(WAIT)
            resp = api.post(f"/api/v1/orders/{order.id}/cancel/", {}, format="json")
            return resp.status_code, resp.json().get("code")

        results, errors = _run_threads(post, post, post)
        self.assertEqual(errors, [])
        self.assertEqual(sorted(results.values()), [(202, "cancel_pending")] * 3)
        self.assertEqual(OneCOperation.objects.filter(order=order, kind=OneCOperation.KIND_CANCEL_ORDER).count(), 1)
        self.assertFalse(Order.objects.get(pk=order.pk).is_cancelled())
        self._drain()
        order.refresh_from_db()
        self.assertTrue(order.is_cancelled())
        self.assertEqual(len(self.fake.calls_to("cancel")), 1)

    # 7. Предохранитель диспетчера

    def test_breaker_counts_only_real_failures(self):
        waiting = [self._order() for _ in range(4)]
        self.fake.fail("orders", *(["timeout"] * 4))
        for order in waiting:
            op = self._scheduled(order)
            operations.process_operation(op.pk)
            cancel_order_and_release_stock(Order.objects.get(pk=order.pk), reason="user_cancel")
        OneCOperation.objects.filter(kind=OneCOperation.KIND_CANCEL_ORDER).update(
            next_attempt_at=timezone.now() - timedelta(minutes=1)
        )
        fresh = self._order()
        fresh_op = self._scheduled(fresh)
        OneCOperation.objects.filter(pk=fresh_op.pk).update(next_attempt_at=timezone.now())
        stats = operations.dispatch_due_operations()
        self.assertNotIn("breaker_open", stats)
        self.assertEqual(stats.get("waiting"), 4)
        fresh_op.refresh_from_db()
        self.assertEqual(fresh_op.status, OneCOperation.STATUS_SUCCEEDED)

        more = [self._scheduled(self._order()) for _ in range(4)]
        self.fake.fail("orders", 503, 503, 503)
        before = len(self.fake.calls_to("orders"))
        OneCOperation.objects.filter(pk__in=[op.pk for op in more]).update(next_attempt_at=None)
        stats = operations.dispatch_due_operations(limit=4)
        self.assertTrue(stats.get("breaker_open"))
        self.assertEqual(len(self.fake.calls_to("orders")) - before, 3)
