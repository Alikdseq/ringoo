"""
Складской учёт по жизненному циклу заказа с 1С.

Резерв каждой позиции принадлежит заказу и складу-источнику; ready проверяет именно его;
completed снимает резерв и списывает quantity на складе-источнике (не на точке выдачи);
cancelled только снимает резерв; снимок остатков 1С не списывает проданное второй раз.
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from decimal import Decimal
from unittest import mock

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone

from rest_framework.test import APIClient

from apps.bonus.models import BonusTransaction
from apps.orders.models import OneCInboundEvent, Order, OrderItem
from apps.orders.services import cancel_order_and_release_stock
from apps.orders.services.transitions import OrderTransitionError, transition_order_status
from apps.payments.models import Payment, PaymentRefund
from apps.payments.services import apply_late_payment_policy
from apps.products.models import Category, Product
from apps.products.sync_models import OneCCatalogImportPlan, OneCCatalogSyncLog
from apps.returns.models import MoneyRefund
from apps.stores import stock_ops
from apps.stores.models import Stock, StockMovement, Store
from integrations.onec.importer import _plan_snapshot_as_of
from integrations.onec.orders import (
    CHECKOUT_RESERVE_REASON,
    INTERNAL_WAREHOUSE_SLUG,
    link_checkout_reservation,
    order_reserve_problems,
)
from tests.test_stage5_vatutina_transfer import _order_payload, _stock

URL = "/api/v1/integrations/1c/orders/status/"
TOKEN = "test-onec-inbound-token-32chars-xx"


def _auth():
    return {"HTTP_X_ONEC_TOKEN": TOKEN}


def _no_refund():
    """Ни прямой возврат ЮKassa, ни возврат через модуль возвратов не вызываются."""
    return (
        mock.patch("integrations.yookassa.client.YooKassaClient.create_refund"),
        mock.patch("apps.returns.services.initiate_money_refund"),
    )


@override_settings(ONE_C_INCOMING_TOKEN=TOKEN)
class _Lifecycle(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.a = Store.objects.create(name="Точка выдачи A", slug="lc-a", address="a", city="c", is_active=True)
        self.b = Store.objects.create(name="Магазин B", slug="lc-b", address="b", city="c", is_active=True)
        self.c = Store.objects.create(name="Магазин C", slug="lc-c", address="c", city="c", is_active=True)
        cat = Category.objects.create(title="LC", slug="lc-cat")
        self.p1, self.p2, self.p3 = (
            Product.objects.create(title=f"Товар {i}", slug=f"lc-p{i}", price=Decimal("100"), category=cat)
            for i in (1, 2, 3)
        )
        for product in (self.p1, self.p2, self.p3):
            for store in (self.a, self.b, self.c):
                Stock.objects.create(product=product, store=store, quantity=5, onec_series_id="")
        self.n = 0

    def _order(
        self,
        lines,
        *,
        payment_type=Order.PAYMENT_CASH,
        payment_status=Order.PAYMENT_STATUS_UNPAID,
        status=Order.STATUS_PROCESSING,
        link=True,
        user=None,
    ):
        """Заказ с точкой выдачи A и резервом каждой позиции на её складе, как после checkout."""
        self.n += 1
        order = Order.objects.create(
            order_number=f"ORD-LC-{self.n:04d}",
            user=user,
            full_name="Покупатель",
            phone="+79000000000",
            delivery_type=Order.DELIVERY_PICKUP,
            store=self.a,
            payment_type=payment_type,
            payment_status=payment_status,
            status=status,
            total_amount=Decimal("100") * sum(qty for _, _, qty in lines),
            consent_personal_data=True,
        )
        for product, store, qty in lines:
            item = OrderItem.objects.create(
                order=order,
                product=product,
                product_title=product.title,
                quantity=qty,
                price=Decimal("100"),
                item_total=Decimal("100") * qty,
                source_store=store,
            )
            key = f"reserve:checkout:{uuid.uuid4().hex}"
            self.assertTrue(
                stock_ops.reserve_at_store(product.pk, store.pk, qty, idempotency_key=key, reason=CHECKOUT_RESERVE_REASON)
            )
            if link:
                link_checkout_reservation(order, item, key)
        if any(store != self.a for _, store, _ in lines):
            order.transfer_state = Order.TRANSFER_AWAITING_ARRIVAL
            order.save(update_fields=["transfer_state"])
        return order

    def _three_store_order(self, **kw):
        return self._order([(self.p1, self.a, 1), (self.p2, self.b, 2), (self.p3, self.c, 1)], **kw)

    def _qr(self, product, store):
        s = Stock.objects.get(product=product, store=store)
        return (s.quantity, s.reserved_quantity)

    def _all_stock(self):
        return sorted(
            (str(s.product_id), str(s.store_id), s.quantity, s.reserved_quantity) for s in Stock.objects.all()
        )

    def _post(self, order, event_id, status, result=None):
        body = {"order_number": order.order_number, "status": status, "event_id": event_id}
        if result:
            body["result"] = result
        return self.client.post(URL, body, format="json", **_auth())

    def _deductions(self, order):
        return StockMovement.objects.filter(operation=StockMovement.OP_DEDUCTION, order=order)


class ReserveOwnershipTests(_Lifecycle):
    def test_each_item_reserved_at_its_own_source_store(self):
        order = self._three_store_order()
        for item in order.items.all():
            own = StockMovement.objects.filter(order_item=item, operation=StockMovement.OP_RESERVE, success=True)
            self.assertEqual(list(own.values_list("store_id", "quantity")), [(item.source_store_id, item.quantity)])
        self.assertEqual(self._qr(self.p1, self.a), (5, 1))
        self.assertEqual(self._qr(self.p2, self.b), (5, 2))
        self.assertEqual(self._qr(self.p3, self.c), (5, 1))
        self.assertEqual(order_reserve_problems(order), [])

    def test_processing_changes_nothing_but_status(self):
        order = self._three_store_order(status=Order.STATUS_NEW)
        stock, movements = self._all_stock(), StockMovement.objects.count()
        r = self._post(order, "lc-proc", "processing")
        self.assertEqual(r.status_code, 200, r.data)
        order.refresh_from_db()
        self.assertEqual(order.status, Order.STATUS_PROCESSING)
        self.assertEqual((order.payment_status, order.payment_type), (Order.PAYMENT_STATUS_UNPAID, Order.PAYMENT_CASH))
        self.assertEqual(order.transfer_state, Order.TRANSFER_AWAITING_ARRIVAL)
        self.assertEqual(self._all_stock(), stock)
        self.assertEqual(StockMovement.objects.count(), movements)
        self.assertFalse(Payment.objects.exists())

    def test_ready_confirms_arrival_without_any_stock_change(self):
        order = self._three_store_order()
        sources = {item.pk: item.source_store_id for item in order.items.all()}
        stock, movements = self._all_stock(), StockMovement.objects.count()
        r = self._post(order, "lc-ready", "ready")
        self.assertEqual(r.status_code, 200, r.data)
        order.refresh_from_db()
        self.assertEqual(order.status, Order.STATUS_READY)
        self.assertEqual(order.transfer_state, Order.TRANSFER_ARRIVED)
        self.assertIsNotNone(order.transfer_arrived_at)
        self.assertEqual({item.pk: item.source_store_id for item in order.items.all()}, sources)
        self.assertEqual(self._all_stock(), stock)
        self.assertEqual(StockMovement.objects.count(), movements)

    def test_ready_rejected_when_only_another_order_holds_the_reserve(self):
        other = self._order([(self.p2, self.b, 1)])
        order = self._order([(self.p2, self.b, 1)], link=False)
        # Резерв текущего заказа «потерян»; на складе B удерживается ровно резерв другого заказа.
        own_key = StockMovement.objects.get(order__isnull=True, reason=CHECKOUT_RESERVE_REASON).idempotency_key
        stock_ops.release_at_store(self.p2.pk, self.b.pk, 1, idempotency_key=f"release:lost:{own_key}")
        StockMovement.objects.filter(idempotency_key=own_key).update(created_at=timezone.now() - timedelta(days=1))
        self.assertEqual(self._qr(self.p2, self.b), (5, 1))

        r = self._post(order, "lc-ready-foreign", "ready")
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.data["error"], "reserve_not_verified")
        order.refresh_from_db()
        self.assertEqual(order.status, Order.STATUS_PROCESSING)
        self.assertEqual(order.transfer_state, Order.TRANSFER_AWAITING_ARRIVAL)
        self.assertFalse(OneCInboundEvent.objects.filter(event_id="lc-ready-foreign").exists())
        self.assertEqual(order_reserve_problems(other), [])
        self.assertEqual(self._post(other, "lc-ready-other", "ready").status_code, 200)

    def test_ready_rejected_when_one_item_reserve_is_missing(self):
        order = self._three_store_order()
        item = order.items.get(product=self.p3)
        stock_ops.release_at_store(
            self.p3.pk,
            self.c.pk,
            1,
            idempotency_key=f"release:order:{order.pk}:item:{item.pk}",
            order_id=order.pk,
            order_item_id=item.pk,
        )
        with self.assertLogs("integrations.onec.inbound", level="WARNING") as logs:
            r = self._post(order, "lc-ready-missing", "ready")
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.data["error"], "reserve_not_verified")
        self.assertIn(str(item.pk), "".join(logs.output))
        order.refresh_from_db()
        self.assertEqual(order.status, Order.STATUS_PROCESSING)
        self.assertIsNone(order.transfer_arrived_at)

    def test_ready_rejected_when_stock_row_lost_the_reserve(self):
        order = self._order([(self.p2, self.b, 2)])
        Stock.objects.filter(product=self.p2, store=self.b).update(reserved_quantity=1)
        r = self._post(order, "lc-ready-row", "ready")
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.data["error"], "reserve_not_verified")

    def test_legacy_unlinked_checkout_reserve_is_linked_to_its_item(self):
        order = self._order([(self.p2, self.b, 1)], link=False)
        r = self._post(order, "lc-ready-legacy", "ready")
        self.assertEqual(r.status_code, 200, r.data)
        item = order.items.get()
        self.assertEqual(
            StockMovement.objects.filter(order_item=item, operation=StockMovement.OP_RESERVE).count(), 1
        )

    def test_legacy_reserve_outside_checkout_window_is_not_taken(self):
        order = self._order([(self.p2, self.b, 1)], link=False)
        StockMovement.objects.filter(reason=CHECKOUT_RESERVE_REASON).update(
            created_at=timezone.now() - timedelta(hours=1)
        )
        r = self._post(order, "lc-ready-legacy-old", "ready")
        self.assertEqual(r.status_code, 409)
        self.assertFalse(StockMovement.objects.filter(order_item__isnull=False).exists())


@override_settings(
    CELERY_TASK_ALWAYS_EAGER=True,
    CACHES={
        "default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"},
        "sessions": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"},
    },
)
class CheckoutLinksReserveTests(TestCase):
    def test_checkout_links_every_line_reserve_to_order_item(self):
        vatutina, _ = Store.objects.update_or_create(
            slug="vatutina-33",
            defaults={"name": "Ватутина", "city": "Новосибирск", "address": "Ватутина, 33", "is_active": True},
        )
        tech, _ = Store.objects.update_or_create(
            slug=INTERNAL_WAREHOUSE_SLUG,
            defaults={"name": "Склад", "city": "Новосибирск", "address": "склад", "is_active": True},
        )
        cat = Category.objects.create(title="Checkout", slug="lc-checkout-cat")
        product = Product.objects.create(
            title="Phone", slug="lc-checkout-phone", price=Decimal("1000.00"), category=cat, is_active=True
        )
        _stock(product, vatutina, 1)
        _stock(product, tech, 5)
        resp = APIClient().post("/api/v1/orders/", _order_payload(vatutina, product, qty=3, total="3000.00"), format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        order = Order.objects.get(pk=resp.json()["id"])
        by_store = {}
        for item in order.items.all():
            own = StockMovement.objects.get(order_item=item, operation=StockMovement.OP_RESERVE)
            self.assertEqual((own.order_id, own.store_id, own.quantity), (order.pk, item.source_store_id, item.quantity))
            by_store[item.source_store_id] = item.quantity
        self.assertEqual(by_store, {vatutina.pk: 1, tech.pk: 2})
        self.assertEqual(order_reserve_problems(order), [])


class CompletionTests(_Lifecycle):
    def test_completed_deducts_each_item_at_its_source_store(self):
        order = self._three_store_order()
        self.assertEqual(self._post(order, "lc-ready", "ready").status_code, 200)
        refund, money = _no_refund()
        with refund as yk_refund, money as money_refund:
            r = self._post(order, "lc-done", "closed", "completed")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data["payment_status"], Order.PAYMENT_STATUS_PAID)

        self.assertEqual(self._qr(self.p1, self.a), (4, 0))
        self.assertEqual(self._qr(self.p2, self.b), (3, 0))
        self.assertEqual(self._qr(self.p3, self.c), (4, 0))
        # Точка выдачи не подменяет склад-источник: остатки товаров 2 и 3 в A не тронуты.
        self.assertEqual(self._qr(self.p2, self.a), (5, 0))
        self.assertEqual(self._qr(self.p3, self.a), (5, 0))
        deductions = {
            (m.order_item.product_id, m.store_id, m.quantity) for m in self._deductions(order).select_related("order_item")
        }
        self.assertEqual(deductions, {(self.p1.pk, self.a.pk, 1), (self.p2.pk, self.b.pk, 2), (self.p3.pk, self.c.pk, 1)})
        for item in order.items.all():
            self.assertIn(item.source_store_id, (self.a.pk, self.b.pk, self.c.pk))

        order.refresh_from_db()
        self.assertEqual((order.payment_status, order.payment_type), (Order.PAYMENT_STATUS_PAID, Order.PAYMENT_CASH))
        self.assertFalse(Payment.objects.exists())
        yk_refund.assert_not_called()
        money_refund.assert_not_called()

    def test_repeated_completed_events_do_not_deduct_twice(self):
        order = self._three_store_order(status=Order.STATUS_READY)
        self.assertEqual(self._post(order, "lc-done", "closed", "completed").status_code, 200)
        stock, movements = self._all_stock(), StockMovement.objects.count()

        dup = self._post(order, "lc-done", "closed", "completed")
        self.assertIs(dup.data["duplicate"], True)
        again = self._post(order, "lc-done-2", "closed", "completed")
        self.assertEqual(again.status_code, 200, again.data)
        self.assertIs(again.data["duplicate"], False)
        transition_order_status(Order.objects.get(pk=order.pk), "completed", reason="repeat")

        self.assertEqual(self._all_stock(), stock)
        self.assertEqual(StockMovement.objects.count(), movements)
        self.assertEqual(self._deductions(order).count(), 3)

    def test_same_event_id_with_other_content_is_409_without_changes(self):
        order = self._three_store_order(status=Order.STATUS_READY)
        self.assertEqual(self._post(order, "lc-evt", "closed", "completed").status_code, 200)
        stock = self._all_stock()
        r = self._post(order, "lc-evt", "closed", "cancelled")
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.data["error"], "event_id_conflict")
        self.assertEqual(self._all_stock(), stock)

    def test_deduction_never_makes_quantity_negative(self):
        order = self._order([(self.p2, self.b, 2)], status=Order.STATUS_READY)
        # Снимок 1С уже успел уменьшить остаток раньше события выдачи.
        Stock.objects.filter(product=self.p2, store=self.b).update(quantity=1)
        self.assertEqual(self._post(order, "lc-done-short", "closed", "completed").status_code, 200)
        self.assertEqual(self._qr(self.p2, self.b), (0, 0))
        movement = self._deductions(order).get()
        self.assertEqual((movement.quantity, movement.stock_quantity_before, movement.stock_quantity_after), (2, 1, 0))
        self.assertEqual(movement.error_message, "quantity_short")

    def test_completed_online_with_gateway_payment_keeps_history(self):
        order = self._three_store_order(
            status=Order.STATUS_READY, payment_type=Order.PAYMENT_ONLINE, payment_status=Order.PAYMENT_STATUS_PAID
        )
        payment = Payment.objects.create(
            order=order,
            provider=Payment.PROVIDER_YOOKASSA,
            status=Payment.STATUS_PAID,
            amount=order.total_amount,
            amount_kopecks=int(order.total_amount * 100),
            merchant_order_number="lc-yk-1",
            yookassa_payment_id="lc-yk-1",
        )
        updated_at = payment.updated_at
        self.assertEqual(self._post(order, "lc-done-online", "closed", "completed").status_code, 200)
        order.refresh_from_db()
        payment.refresh_from_db()
        self.assertEqual((order.payment_status, order.payment_type), (Order.PAYMENT_STATUS_PAID, Order.PAYMENT_ONLINE))
        self.assertEqual((payment.status, payment.updated_at), (Payment.STATUS_PAID, updated_at))
        self.assertEqual(Payment.objects.filter(order=order).count(), 1)

    def test_completed_online_without_gateway_payment_is_logged_not_faked(self):
        order = self._order([(self.p1, self.a, 1)], status=Order.STATUS_READY, payment_type=Order.PAYMENT_ONLINE)
        with self.assertLogs("integrations.onec.inbound", level="WARNING") as logs:
            r = self._post(order, "lc-done-online-unpaid", "closed", "completed")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertIn("online payment not confirmed", "".join(logs.output))
        order.refresh_from_db()
        self.assertEqual((order.payment_status, order.payment_type), (Order.PAYMENT_STATUS_PAID, Order.PAYMENT_ONLINE))
        self.assertFalse(Payment.objects.exists())

    def test_card_on_pickup_completed_becomes_paid(self):
        order = self._order([(self.p1, self.a, 1)], status=Order.STATUS_READY, payment_type=Order.PAYMENT_CARD_ON_DELIVERY)
        self.assertEqual(self._post(order, "lc-done-card", "closed", "completed").status_code, 200)
        order.refresh_from_db()
        self.assertEqual(
            (order.payment_status, order.payment_type), (Order.PAYMENT_STATUS_PAID, Order.PAYMENT_CARD_ON_DELIVERY)
        )
        self.assertFalse(Payment.objects.exists())

    def test_refunded_payment_status_is_not_overwritten(self):
        order = self._order(
            [(self.p1, self.a, 1)], status=Order.STATUS_READY, payment_status=Order.PAYMENT_STATUS_REFUNDED
        )
        self.assertEqual(self._post(order, "lc-done-refunded", "closed", "completed").status_code, 200)
        order.refresh_from_db()
        self.assertEqual(order.payment_status, Order.PAYMENT_STATUS_REFUNDED)

    def test_admin_completion_also_deducts_at_source(self):
        order = self._order([(self.p2, self.b, 1)], status=Order.STATUS_READY)
        transition_order_status(order, "completed", reason="admin_update")
        self.assertEqual(self._qr(self.p2, self.b), (4, 0))
        self.assertEqual(self._qr(self.p2, self.a), (5, 0))


class CancelTests(_Lifecycle):
    def test_cancelled_releases_each_source_without_deduction_and_refund(self):
        order = self._three_store_order(payment_type=Order.PAYMENT_ONLINE, payment_status=Order.PAYMENT_STATUS_PAID)
        Payment.objects.create(
            order=order,
            provider=Payment.PROVIDER_YOOKASSA,
            status=Payment.STATUS_PAID,
            amount=order.total_amount,
            amount_kopecks=int(order.total_amount * 100),
            merchant_order_number="lc-yk-c",
            yookassa_payment_id="lc-yk-c",
        )
        refund, money = _no_refund()
        with refund as yk_refund, money as money_refund, mock.patch("apps.orders.tasks.enqueue_order_cancel"):
            r = self._post(order, "lc-cancel", "closed", "cancelled")
            self.assertEqual(r.status_code, 200, r.data)
            movements = StockMovement.objects.count()
            self.assertEqual(self._post(order, "lc-cancel-2", "closed", "cancelled").status_code, 200)
        for product, store in ((self.p1, self.a), (self.p2, self.b), (self.p3, self.c)):
            self.assertEqual(self._qr(product, store), (5, 0))
        self.assertFalse(self._deductions(order).exists())
        self.assertEqual(StockMovement.objects.count(), movements)
        order.refresh_from_db()
        self.assertTrue(order.is_cancelled())
        self.assertEqual((order.payment_status, order.payment_type), (Order.PAYMENT_STATUS_PAID, Order.PAYMENT_ONLINE))
        self.assertEqual(Payment.objects.get(order=order).status, Payment.STATUS_PAID)
        yk_refund.assert_not_called()
        money_refund.assert_not_called()
        self.assertFalse(PaymentRefund.objects.exists())
        self.assertFalse(MoneyRefund.objects.exists())

    def test_cancel_after_arrival_releases_source_not_pickup(self):
        order = self._order([(self.p2, self.b, 1)])
        self.assertEqual(self._post(order, "lc-ready", "ready").status_code, 200)
        self.assertEqual(self._post(order, "lc-cancel-ready", "closed", "cancelled").status_code, 200)
        self.assertEqual(self._qr(self.p2, self.b), (5, 0))
        self.assertEqual(self._qr(self.p2, self.a), (5, 0))
        self.assertEqual(order.items.get().source_store_id, self.b.pk)


class CompletedOrderCancelTests(_Lifecycle):
    """closed+cancelled после closed+completed: списанное при выдаче возвращается на склад-источник."""

    def _completed(self, lines=None, **kw):
        order = self._order(lines or [(self.p1, self.a, 1), (self.p2, self.b, 2), (self.p3, self.c, 1)], **kw)
        self.assertEqual(self._post(order, f"done-{order.pk}", "ready").status_code, 200)
        self.assertEqual(self._post(order, f"done-{order.pk}-c", "closed", "completed").status_code, 200)
        return order

    def _restocks(self, order):
        return StockMovement.objects.filter(operation=StockMovement.OP_RESTOCK, order=order)

    def test_cancel_after_completion_returns_stock_example(self):
        Stock.objects.filter(product=self.p2, store=self.b).update(quantity=10)
        order = self._order([(self.p2, self.b, 1)], status=Order.STATUS_READY)
        self.assertEqual(self._qr(self.p2, self.b), (10, 1))
        self.assertEqual(self._post(order, "ex-done", "closed", "completed").status_code, 200)
        self.assertEqual(self._qr(self.p2, self.b), (9, 0))
        r = self._post(order, "ex-cancel", "closed", "cancelled")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual((r.data["order_status"], r.data["closure_result"]), ("closed", "cancelled"))
        self.assertEqual(self._qr(self.p2, self.b), (10, 0))
        order.refresh_from_db()
        self.assertTrue(order.is_cancelled())

    def test_each_item_returns_to_its_source_store_and_history_is_kept(self):
        order = self._completed()
        before_other = {
            (p, s): self._qr(p, s)
            for p in (self.p1, self.p2, self.p3)
            for s in (self.a, self.b, self.c)
            if (p, s) not in ((self.p1, self.a), (self.p2, self.b), (self.p3, self.c))
        }
        refund, money = _no_refund()
        with refund as yk_refund, money as money_refund:
            self.assertEqual(self._post(order, "mc-cancel", "closed", "cancelled").status_code, 200)
        for product, store in ((self.p1, self.a), (self.p2, self.b), (self.p3, self.c)):
            self.assertEqual(self._qr(product, store), (5, 0))
        self.assertEqual({k: self._qr(*k) for k in before_other}, before_other)
        self.assertEqual(
            {(m.order_item.product_id, m.store_id, m.quantity) for m in self._restocks(order).select_related("order_item")},
            {(self.p1.pk, self.a.pk, 1), (self.p2.pk, self.b.pk, 2), (self.p3.pk, self.c.pk, 1)},
        )
        self.assertEqual(self._deductions(order).filter(success=True).count(), 3)
        for item in order.items.all():
            self.assertIn(item.source_store_id, (self.a.pk, self.b.pk, self.c.pk))
        yk_refund.assert_not_called()
        money_refund.assert_not_called()

    def test_repeated_cancel_events_do_not_restock_twice(self):
        order = self._completed()
        self.assertEqual(self._post(order, "rp-cancel", "closed", "cancelled").status_code, 200)
        stock, movements = self._all_stock(), StockMovement.objects.count()
        dup = self._post(order, "rp-cancel", "closed", "cancelled")
        self.assertIs(dup.data["duplicate"], True)
        again = self._post(order, "rp-cancel-2", "closed", "cancelled")
        self.assertEqual(again.status_code, 200, again.data)
        self.assertIs(again.data["duplicate"], False)
        conflict = self._post(order, "rp-cancel", "closed", "completed")
        self.assertEqual((conflict.status_code, conflict.data["error"]), (409, "event_id_conflict"))
        self.assertEqual(self._all_stock(), stock)
        self.assertEqual(StockMovement.objects.count(), movements)
        self.assertEqual(self._restocks(order).count(), 3)

    def test_completion_after_cancel_of_completed_order_is_rejected(self):
        order = self._completed()
        self.assertEqual(self._post(order, "cc-cancel", "closed", "cancelled").status_code, 200)
        stock = self._all_stock()
        r = self._post(order, "cc-done-again", "closed", "completed")
        self.assertEqual((r.status_code, r.data["error"]), (409, "order_closed"))
        self.assertEqual(self._all_stock(), stock)

    def test_other_order_reserve_untouched(self):
        order = self._completed([(self.p2, self.b, 1)])
        other = self._order([(self.p2, self.b, 1)])
        self.assertEqual(self._qr(self.p2, self.b), (4, 1))
        self.assertEqual(self._post(order, "oo-cancel", "closed", "cancelled").status_code, 200)
        self.assertEqual(self._qr(self.p2, self.b), (5, 1))
        self.assertEqual(order_reserve_problems(other), [])

    def test_restock_failure_rolls_back_everything_and_retry_restocks_once(self):
        order = self._completed()
        stock, movements = self._all_stock(), StockMovement.objects.count()
        real = stock_ops.restock_at_store
        calls = {"n": 0}

        def failing(*args, **kwargs):
            calls["n"] += 1
            if calls["n"] == 2:
                raise RuntimeError("restock failed")
            return real(*args, **kwargs)

        with mock.patch("apps.stores.stock_ops.restock_at_store", side_effect=failing):
            r = self._post(order, "rb-cancel", "closed", "cancelled")
        self.assertEqual(r.status_code, 500)
        order.refresh_from_db()
        self.assertTrue(order.is_fulfilled())
        self.assertEqual(self._all_stock(), stock)
        self.assertEqual(StockMovement.objects.count(), movements)

        self.assertEqual(self._post(order, "rb-cancel", "closed", "cancelled").status_code, 200)
        self.assertEqual(self._restocks(order).count(), 3)
        for product, store in ((self.p1, self.a), (self.p2, self.b), (self.p3, self.c)):
            self.assertEqual(self._qr(product, store), (5, 0))

    def test_restock_uses_actual_deduction_not_item_quantity(self):
        order = self._order([(self.p2, self.b, 2)], status=Order.STATUS_READY)
        Stock.objects.filter(product=self.p2, store=self.b).update(quantity=1)
        self.assertEqual(self._post(order, "sh-done", "closed", "completed").status_code, 200)
        self.assertEqual(self._qr(self.p2, self.b), (0, 0))
        self.assertEqual(self._post(order, "sh-cancel", "closed", "cancelled").status_code, 200)
        self.assertEqual(self._qr(self.p2, self.b), (1, 0))
        self.assertEqual(self._restocks(order).get().quantity, 1)

    def test_completed_without_deduction_history_is_cancelled_without_restock(self):
        order = self._order([(self.p2, self.b, 1)], status=Order.STATUS_READY)
        Order.objects.filter(pk=order.pk).update(status=Order.STATUS_CLOSED, closure_result=Order.CLOSURE_COMPLETED)
        with self.assertLogs("integrations.onec.orders", level="WARNING") as logs:
            self.assertEqual(self._post(order, "nd-cancel", "closed", "cancelled").status_code, 200)
        self.assertIn("no_deduction", "".join(logs.output))
        self.assertEqual(self._qr(self.p2, self.b), (5, 0))
        self.assertFalse(self._restocks(order).exists())

    def test_paid_online_order_keeps_payment_without_refund(self):
        order = self._completed(
            [(self.p1, self.a, 1)], payment_type=Order.PAYMENT_ONLINE, payment_status=Order.PAYMENT_STATUS_PAID
        )
        payment = Payment.objects.create(
            order=order,
            provider=Payment.PROVIDER_YOOKASSA,
            status=Payment.STATUS_PAID,
            amount=order.total_amount,
            amount_kopecks=int(order.total_amount * 100),
            merchant_order_number="cc-yk-1",
            yookassa_payment_id="cc-yk-1",
        )
        refund, money = _no_refund()
        with refund as yk_refund, money as money_refund:
            r = self._post(order, "pay-cancel", "closed", "cancelled")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data["payment_status"], Order.PAYMENT_STATUS_PAID)
        order.refresh_from_db()
        payment.refresh_from_db()
        self.assertEqual((order.payment_status, order.payment_type), (Order.PAYMENT_STATUS_PAID, Order.PAYMENT_ONLINE))
        self.assertEqual(payment.status, Payment.STATUS_PAID)
        self.assertFalse(PaymentRefund.objects.exists())
        self.assertFalse(MoneyRefund.objects.exists())
        yk_refund.assert_not_called()
        money_refund.assert_not_called()

    def test_admin_and_customer_paths_still_cannot_cancel_completed_order(self):
        order = self._completed([(self.p1, self.a, 1)])
        with self.assertRaises(OrderTransitionError):
            transition_order_status(Order.objects.get(pk=order.pk), "cancelled", reason="admin_update")
        self.assertFalse(self._restocks(order).exists())


class OtherOrderReserveTests(_Lifecycle):
    def setUp(self):
        super().setUp()
        Stock.objects.filter(product=self.p2, store=self.b).update(quantity=7)

    def test_completion_deducts_own_unit_and_keeps_other_order_reserve(self):
        order = self._order([(self.p2, self.b, 1)], status=Order.STATUS_READY)
        other = self._order([(self.p2, self.b, 1)], status=Order.STATUS_READY)
        self.assertEqual(self._qr(self.p2, self.b), (7, 2))
        self.assertEqual(self._post(order, "lc-own-done", "closed", "completed").status_code, 200)
        self.assertEqual(self._qr(self.p2, self.b), (6, 1))
        self.assertEqual(self._post(other, "lc-other-done", "closed", "completed").status_code, 200)
        self.assertEqual(self._qr(self.p2, self.b), (5, 0))

    def test_cancel_releases_own_unit_and_keeps_other_order_reserve(self):
        order = self._order([(self.p2, self.b, 1)])
        other = self._order([(self.p2, self.b, 1)])
        with mock.patch("apps.orders.tasks.enqueue_order_cancel"):
            self.assertEqual(self._post(order, "lc-own-cancel", "closed", "cancelled").status_code, 200)
        self.assertEqual(self._qr(self.p2, self.b), (7, 1))
        self.assertEqual(order_reserve_problems(other), [])


@override_settings(LATE_ONLINE_PAYMENT_POLICY="revive")
class LatePaymentReviveTests(_Lifecycle):
    """Отмена → поздняя оплата → повторный резерв: каждый цикл снимается своим ключом, без утечек."""

    def _online_order(self):
        return self._order([(self.p2, self.b, 1)], payment_type=Order.PAYMENT_ONLINE, status=Order.STATUS_NEW)

    def _cancel_unpaid(self, order):
        cancel_order_and_release_stock(
            Order.objects.get(pk=order.pk), reason="online_payment_timeout", skip_onec_cancel=True
        )

    def _late_pay(self, order):
        self.n += 1
        payment = Payment.objects.create(
            order=order,
            provider=Payment.PROVIDER_YOOKASSA,
            status=Payment.STATUS_NEEDS_REVIEW,
            amount=order.total_amount,
            amount_kopecks=int(order.total_amount * 100),
            merchant_order_number=f"lc-late-{self.n}",
            yookassa_payment_id=f"lc-late-{self.n}",
        )
        with mock.patch("apps.orders.tasks.enqueue_order_sync"):
            updated = apply_late_payment_policy(payment.pk)
        self.assertEqual(updated.status, Payment.STATUS_PAID)

    def _release_keys(self, order):
        return sorted(
            StockMovement.objects.filter(operation=StockMovement.OP_RELEASE, order=order).values_list(
                "idempotency_key", flat=True
            )
        )

    def test_revived_reserve_is_released_by_second_cancel(self):
        order = self._online_order()
        self._cancel_unpaid(order)
        self.assertEqual(self._qr(self.p2, self.b), (5, 0))
        self._late_pay(order)
        self.assertEqual(self._qr(self.p2, self.b), (5, 1))
        order.refresh_from_db()
        self.assertEqual((order.status, order.payment_status), (Order.STATUS_PROCESSING, Order.PAYMENT_STATUS_PAID))
        self.assertEqual(order_reserve_problems(order), [])

        self.assertEqual(self._post(order, "lc-revive-cancel", "closed", "cancelled").status_code, 200)
        self.assertEqual(self._post(order, "lc-revive-cancel-2", "closed", "cancelled").status_code, 200)
        self.assertEqual(self._qr(self.p2, self.b), (5, 0))
        item = order.items.get()
        base = f"release:order:{order.pk}:item:{item.pk}"
        self.assertEqual(self._release_keys(order), [base, f"{base}:revive"])

    def test_revived_order_completion_releases_and_deducts_once(self):
        order = self._online_order()
        self._cancel_unpaid(order)
        self._late_pay(order)
        self.assertEqual(self._post(order, "lc-revive-ready", "ready").status_code, 200)
        self.assertEqual(self._post(order, "lc-revive-done", "closed", "completed").status_code, 200)
        self.assertEqual(self._post(order, "lc-revive-done-2", "closed", "completed").status_code, 200)
        self.assertEqual(self._qr(self.p2, self.b), (4, 0))
        self.assertEqual(self._deductions(order).count(), 1)

    def test_second_revive_cycle_has_its_own_keys(self):
        order = self._online_order()
        self._cancel_unpaid(order)
        self._late_pay(order)
        self._cancel_unpaid_paid(order)
        # Первая оплата возвращена вручную в кабинете ЮKassa; затем снова поздняя оплата.
        Payment.objects.filter(order=order, status=Payment.STATUS_PAID).update(status=Payment.STATUS_REFUNDED)
        self._late_pay(order)
        self.assertEqual(self._qr(self.p2, self.b), (5, 1))
        self._cancel_unpaid_paid(order)
        self.assertEqual(self._qr(self.p2, self.b), (5, 0))
        item = order.items.get()
        base = f"release:order:{order.pk}:item:{item.pk}"
        self.assertEqual(self._release_keys(order), [base, f"{base}:revive", f"{base}:revive2"])
        reserves = StockMovement.objects.filter(order_item=item, operation=StockMovement.OP_RESERVE, success=True)
        self.assertEqual(reserves.count(), 3)

    def _cancel_unpaid_paid(self, order):
        cancel_order_and_release_stock(
            Order.objects.get(pk=order.pk), reason="onec", allow_paid=True, skip_onec_cancel=True
        )


class SnapshotReconciliationTests(_Lifecycle):
    """Абсолютный остаток 1С и локальное списание Ringoo: без двойного вычитания и «воскрешения» товара."""

    def _complete(self, order):
        transition_order_status(order, "completed", reason="onec_inbound")
        return self._deductions(order).get()

    def _batch(self, qty, as_of, run="run"):
        stock_ops.apply_onec_stock_upserts_batch(
            [stock_ops.OnecStockUpsertItem(self.p2.pk, self.b.pk, "", "", qty)],
            run_id=f"{run}-{uuid.uuid4().hex}",
            snapshot_as_of=as_of,
        )

    def test_snapshot_taken_before_sale_keeps_local_deduction(self):
        order = self._order([(self.p2, self.b, 1)], status=Order.STATUS_READY)
        deduction = self._complete(order)
        self.assertEqual(self._qr(self.p2, self.b), (4, 0))
        # 1С отдала остаток до продажи (5): товар не должен снова стать доступным.
        self._batch(5, deduction.created_at - timedelta(minutes=1))
        self.assertEqual(self._qr(self.p2, self.b), (4, 0))

    def test_snapshot_taken_after_sale_is_not_deducted_twice(self):
        order = self._order([(self.p2, self.b, 1)], status=Order.STATUS_READY)
        deduction = self._complete(order)
        self._batch(4, deduction.created_at + timedelta(minutes=1))
        self.assertEqual(self._qr(self.p2, self.b), (4, 0))

    def test_single_upsert_uses_same_rule(self):
        order = self._order([(self.p2, self.b, 1)], status=Order.STATUS_READY)
        deduction = self._complete(order)
        for qty, shift, expected in ((5, -1, 4), (4, 1, 4)):
            stock_ops.apply_onec_stock_upsert(
                product_id=self.p2.pk,
                store_id=self.b.pk,
                series_id="",
                series_name="",
                quantity=qty,
                snapshot_as_of=deduction.created_at + timedelta(minutes=shift),
            )
            self.assertEqual(self._qr(self.p2, self.b), (expected, 0))

    def _sold_and_returned(self):
        """Выдача (списание в t0) и отказ от выданного заказа (возврат в t0 + 2 мин)."""
        order = self._order([(self.p2, self.b, 1)], status=Order.STATUS_READY)
        deduction = self._complete(order)
        self.assertEqual(self._post(order, f"snap-cancel-{order.pk}", "closed", "cancelled").status_code, 200)
        restock = StockMovement.objects.get(operation=StockMovement.OP_RESTOCK, order=order)
        t0 = deduction.created_at
        StockMovement.objects.filter(pk=restock.pk).update(created_at=t0 + timedelta(minutes=2))
        self.assertEqual(self._qr(self.p2, self.b), (5, 0))
        return t0

    def test_snapshot_between_sale_and_return_adds_return_back(self):
        t0 = self._sold_and_returned()
        # 1С отдала остаток после продажи, но до возврата (4): возврат Ringoo не теряется.
        self._batch(4, t0 + timedelta(minutes=1))
        self.assertEqual(self._qr(self.p2, self.b), (5, 0))

    def test_snapshot_before_sale_and_return_keeps_quantity(self):
        t0 = self._sold_and_returned()
        self._batch(5, t0 - timedelta(minutes=1))
        self.assertEqual(self._qr(self.p2, self.b), (5, 0))

    def test_snapshot_after_sale_and_return_is_taken_as_is(self):
        t0 = self._sold_and_returned()
        self._batch(5, t0 + timedelta(minutes=3))
        self.assertEqual(self._qr(self.p2, self.b), (5, 0))

    def test_single_upsert_adds_return_back(self):
        t0 = self._sold_and_returned()
        stock_ops.apply_onec_stock_upsert(
            product_id=self.p2.pk,
            store_id=self.b.pk,
            series_id="",
            series_name="",
            quantity=4,
            snapshot_as_of=t0 + timedelta(minutes=1),
        )
        self.assertEqual(self._qr(self.p2, self.b), (5, 0))

    def _movement(self, operation, key, qty, at, *, success=True, series=""):
        m = StockMovement.objects.create(
            operation=operation,
            idempotency_key=key,
            quantity=qty,
            product=self.p2,
            store=self.b,
            onec_series_id=series,
            success=success,
        )
        StockMovement.objects.filter(pk=m.pk).update(created_at=at)

    def _net(self, as_of, series=""):
        key = (str(self.p2.pk), str(self.b.pk), series)
        return stock_ops.deducted_since(as_of, [key]).get(key, 0)

    def test_net_of_several_deductions_and_returns(self):
        as_of = timezone.now() - timedelta(minutes=10)
        before, after = as_of - timedelta(minutes=1), as_of + timedelta(minutes=1)
        D, R = StockMovement.OP_DEDUCTION, StockMovement.OP_RESTOCK
        self._movement(D, "deduct:order:old:item:1", 5, before)
        self._movement(R, "restock:order:old:item:1", 4, before)
        self._movement(D, "deduct:order:n1:item:1", 2, after)
        self._movement(D, "deduct:order:n2:item:1", 1, after)
        self._movement(R, "restock:order:n1:item:1", 2, after)
        self._movement(R, "return_restock:n9:1", 3, after)
        self._movement(D, "deduct:order:s1:item:1", 7, after, series="S1")
        self.assertEqual(self._net(as_of), 1)
        self.assertEqual(self._net(as_of, "S1"), 7)
        self._movement(R, "restock:order:n2:item:1", 1, after)
        self._movement(R, "restock:order:n3:item:1", 2, after)
        self.assertEqual(self._net(as_of), -2)

    def test_negative_net_raises_zero_snapshot_in_batch_and_single_upsert(self):
        as_of = timezone.now() - timedelta(minutes=10)
        self._movement(StockMovement.OP_DEDUCTION, "deduct:order:z:item:1", 1, as_of - timedelta(minutes=1))
        self._movement(StockMovement.OP_RESTOCK, "restock:order:z:item:1", 1, as_of + timedelta(minutes=1))
        self.assertEqual(self._net(as_of), -1)
        # 1С отдала 0 (товар продан, возврат ещё не проведён) — возврат Ringoo сохраняется.
        self._batch(0, as_of)
        self.assertEqual(self._qr(self.p2, self.b), (1, 0))
        Stock.objects.filter(product=self.p2, store=self.b).update(quantity=5)
        stock_ops.apply_onec_stock_upsert(
            product_id=self.p2.pk, store_id=self.b.pk, series_id="", series_name="", quantity=0, snapshot_as_of=as_of
        )
        self.assertEqual(self._qr(self.p2, self.b), (1, 0))

    def test_failed_return_is_not_counted(self):
        as_of = timezone.now() - timedelta(minutes=10)
        self._movement(StockMovement.OP_RESTOCK, "restock:order:f:item:1", 2, as_of + timedelta(minutes=1), success=False)
        self.assertEqual(self._net(as_of), 0)
        self._batch(3, as_of)
        self.assertEqual(self._qr(self.p2, self.b), (3, 0))

    def test_failed_deduction_still_counts_as_sale_in_onec(self):
        """stock_row_missing: локально снимать было нечего, но продажа в 1С проведена."""
        as_of = timezone.now() - timedelta(minutes=10)
        self._movement(StockMovement.OP_DEDUCTION, "deduct:order:f:item:1", 1, as_of + timedelta(minutes=1), success=False)
        self.assertEqual(self._net(as_of), 1)
        self._batch(5, as_of)
        self.assertEqual(self._qr(self.p2, self.b), (4, 0))

    def test_returns_module_restock_is_still_overwritten_by_snapshot(self):
        as_of = timezone.now() - timedelta(minutes=1)
        stock_ops.restock_at_store(self.p2.pk, self.b.pk, 1, idempotency_key="return_restock:lc:1")
        self.assertEqual(self._qr(self.p2, self.b), (6, 0))
        self._batch(5, as_of)
        self.assertEqual(self._qr(self.p2, self.b), (5, 0))

    def test_snapshot_keeps_open_order_reserve(self):
        order = self._order([(self.p2, self.b, 2)])
        self._batch(7, timezone.now())
        self.assertEqual(self._qr(self.p2, self.b), (7, 2))
        self.assertEqual(order_reserve_problems(order), [])
        self.assertEqual(self._post(order, "lc-ready-after-sync", "ready").status_code, 200)

    def test_plan_as_of_is_dry_run_start(self):
        started = timezone.now() - timedelta(minutes=10)
        log = OneCCatalogSyncLog.objects.create(
            run_id="lc-run",
            sync_type=OneCCatalogSyncLog.TYPE_CATALOG,
            source=OneCCatalogSyncLog.SOURCE_API,
            status=OneCCatalogSyncLog.STATUS_RUNNING,
            dry_run=True,
            started_at=started,
        )
        plan = OneCCatalogImportPlan.objects.create(
            checksum="0" * 64,
            schema_version=1,
            canonical_payload={},
            snapshot_policy="full_snapshot",
            expires_at=timezone.now() + timedelta(hours=1),
            dry_run_sync_log=log,
        )
        self.assertEqual(_plan_snapshot_as_of(plan.pk), started)
        plan.dry_run_sync_log = None
        plan.save(update_fields=["dry_run_sync_log"])
        self.assertEqual(_plan_snapshot_as_of(plan.pk), plan.created_at)
        self.assertIsNone(_plan_snapshot_as_of(uuid.uuid4()))


class PhysicalReserveAvailableTests(_Lifecycle):
    """
    Физический остаток 1С (quantity), резерв Ringoo (reserved_quantity) и доступное (разность)
    на полном жизненном цикле: снимок 1С не трогает резерв и не вычитает его второй раз.
    """

    def setUp(self):
        super().setUp()
        Stock.objects.filter(product=self.p2, store=self.b).update(quantity=10)
        self.orders = [self._order([(self.p2, self.b, 1)], status=Order.STATUS_READY) for _ in range(3)]
        self.assertEqual(self._state(), (10, 3, 7))

    def _state(self, store=None):
        store = store or self.b
        qty, reserved = self._qr(self.p2, store)
        return qty, reserved, Stock.available_quantity_at_store(self.p2.pk, store.pk)

    def _sync(self, qty, as_of=None, run=None):
        return stock_ops.apply_onec_stock_upserts_batch(
            [stock_ops.OnecStockUpsertItem(self.p2.pk, self.b.pk, "", "", qty)],
            run_id=run or f"sync-{uuid.uuid4().hex}",
            snapshot_as_of=as_of or timezone.now(),
        )

    def _ops(self, *operations):
        return StockMovement.objects.filter(operation__in=operations).count()

    def test_sync_with_existing_reserve(self):
        self._sync(10)
        self.assertEqual(self._state(), (10, 3, 7))
        stock_ops.apply_onec_stock_upsert(
            product_id=self.p2.pk,
            store_id=self.b.pk,
            series_id="",
            series_name="",
            quantity=10,
            snapshot_as_of=timezone.now(),
        )
        self.assertEqual(self._state(), (10, 3, 7))
        for order in self.orders:
            self.assertEqual(order_reserve_problems(order), [])

    def test_repeated_sync_changes_nothing(self):
        stock_ops_before = self._ops(
            StockMovement.OP_RESERVE, StockMovement.OP_RELEASE, StockMovement.OP_DEDUCTION, StockMovement.OP_RESTOCK
        )
        self._sync(10, run="same-run")
        reconciliations = self._ops(StockMovement.OP_RECONCILIATION)
        for _ in range(3):
            self.assertEqual(self._sync(10, run="same-run")["skipped_idempotent"], 1)
        self.assertEqual(self._ops(StockMovement.OP_RECONCILIATION), reconciliations)
        for _ in range(3):
            self._sync(10)
            self.assertEqual(self._state(), (10, 3, 7))
        self.assertEqual(
            StockMovement.objects.filter(operation=StockMovement.OP_RECONCILIATION, quantity__gt=0).count(), 0
        )
        self.assertEqual(
            self._ops(
                StockMovement.OP_RESERVE,
                StockMovement.OP_RELEASE,
                StockMovement.OP_DEDUCTION,
                StockMovement.OP_RESTOCK,
            ),
            stock_ops_before,
        )

    def test_cancel_unfinished_order_releases_only_reserve(self):
        self.assertEqual(self._post(self.orders[0], "pra-cancel", "closed", "cancelled").status_code, 200)
        self.assertEqual(self._state(), (10, 2, 8))
        self.assertEqual(self._ops(StockMovement.OP_RESTOCK, StockMovement.OP_DEDUCTION), 0)
        self._sync(10)
        self.assertEqual(self._state(), (10, 2, 8))

    def test_completion_deducts_once_and_releases_once(self):
        order = self.orders[0]
        self.assertEqual(self._post(order, "pra-done", "closed", "completed").status_code, 200)
        self.assertEqual(self._state(), (9, 2, 7))
        self.assertEqual(self._post(order, "pra-done", "closed", "completed").data["duplicate"], True)
        self.assertEqual(self._post(order, "pra-done-2", "closed", "completed").status_code, 200)
        self.assertEqual(self._state(), (9, 2, 7))
        self.assertEqual(self._deductions(order).count(), 1)
        self.assertEqual(
            StockMovement.objects.filter(operation=StockMovement.OP_RELEASE, order=order, success=True).count(), 1
        )

    def test_sync_after_completion_does_not_restore_sold_unit(self):
        before_sale = timezone.now() - timedelta(minutes=1)
        self.assertEqual(self._post(self.orders[0], "pra-done-s", "closed", "completed").status_code, 200)
        # Снимок снят до продажи (10): продажа вычитается, проданная единица не возвращается.
        self._sync(10, as_of=before_sale)
        self.assertEqual(self._state(), (9, 2, 7))
        # Снимок после продажи (9) — как есть.
        self._sync(9)
        self.assertEqual(self._state(), (9, 2, 7))
        # 1С продала ещё одну единицу вне Ringoo: резерв остаётся, доступное уменьшается.
        self._sync(8)
        self.assertEqual(self._state(), (8, 2, 6))

    def test_sync_below_reserve_keeps_reserve_and_blocks_new_reserve(self):
        self._sync(2)
        self.assertEqual(self._state(), (2, 3, 0))
        self.assertFalse(stock_ops.reserve_at_store(self.p2.pk, self.b.pk, 1))
        self._sync(10)
        self.assertEqual(self._state(), (10, 3, 7))

    def test_stores_are_independent(self):
        Stock.objects.filter(product=self.p2, store=self.c).update(quantity=5)
        other = self._order([(self.p2, self.c, 1)], status=Order.STATUS_READY)
        self.assertEqual(self._state(self.c), (5, 1, 4))
        self.assertEqual(self._state(), (10, 3, 7))

        self._sync(10)
        self.assertEqual(self._post(self.orders[0], "st-done", "closed", "completed").status_code, 200)
        self.assertEqual(self._post(self.orders[1], "st-cancel", "closed", "cancelled").status_code, 200)
        self.assertEqual(self._post(self.orders[0], "st-cancel-done", "closed", "cancelled").status_code, 200)
        self.assertEqual(self._state(), (10, 1, 9))
        self.assertEqual(self._state(self.c), (5, 1, 4))
        self.assertEqual(order_reserve_problems(other), [])

    def test_repeated_completion_and_cancel_events(self):
        order = self.orders[0]
        for event_id in ("rep-done", "rep-done", "rep-done-2"):
            self._post(order, event_id, "closed", "completed")
        self.assertEqual(self._state(), (9, 2, 7))
        for event_id in ("rep-cancel", "rep-cancel", "rep-cancel-2"):
            self.assertEqual(self._post(order, event_id, "closed", "cancelled").status_code, 200)
        self.assertEqual(self._state(), (10, 2, 8))
        self.assertEqual(self._deductions(order).count(), 1)
        self.assertEqual(StockMovement.objects.filter(operation=StockMovement.OP_RESTOCK, order=order).count(), 1)
        self.assertEqual(
            StockMovement.objects.filter(operation=StockMovement.OP_RELEASE, order=order, success=True).count(), 1
        )


class SerialStockLifecycleTests(_Lifecycle):
    """Серия — одна физическая единица на складе: 0 или 1 при любых событиях и снимках."""

    SERIES = ("00000004", "00000005", "00000006")

    def setUp(self):
        super().setUp()
        Stock.objects.filter(product=self.p1, store=self.b).delete()
        for sid in self.SERIES:
            Stock.objects.create(product=self.p1, store=self.b, quantity=1, onec_series_id=sid, onec_series_name=sid)

    def _series_order(self, sid, status=Order.STATUS_READY):
        self.n += 1
        order = Order.objects.create(
            order_number=f"ORD-SR-{self.n:04d}",
            full_name="Покупатель",
            phone="+79000000000",
            delivery_type=Order.DELIVERY_PICKUP,
            store=self.b,
            payment_type=Order.PAYMENT_CASH,
            status=status,
            total_amount=Decimal("100"),
            consent_personal_data=True,
        )
        item = OrderItem.objects.create(
            order=order,
            product=self.p1,
            product_title=self.p1.title,
            quantity=1,
            price=Decimal("100"),
            item_total=Decimal("100"),
            source_store=self.b,
            onec_series_id=sid,
        )
        key = f"reserve:checkout:{uuid.uuid4().hex}"
        self.assertTrue(
            stock_ops.reserve_at_store(
                self.p1.pk, self.b.pk, 1, series_id=sid, idempotency_key=key, reason=CHECKOUT_RESERVE_REASON
            )
        )
        link_checkout_reservation(order, item, key)
        return order

    def _s(self, sid):
        row = Stock.objects.get(product=self.p1, store=self.b, onec_series_id=sid)
        return row.quantity, row.reserved_quantity

    def _sync(self, quantities, as_of=None):
        stock_ops.apply_onec_stock_upserts_batch(
            [stock_ops.OnecStockUpsertItem(self.p1.pk, self.b.pk, sid, sid, q) for sid, q in quantities.items()],
            run_id=f"sr-{uuid.uuid4().hex}",
            snapshot_as_of=as_of or timezone.now(),
        )

    def _all_series_ok(self):
        for row in Stock.objects.filter(product=self.p1).exclude(onec_series_id=""):
            self.assertLessEqual(row.quantity, 1, row.onec_series_id)

    def test_reserved_series_is_not_available_to_another_order(self):
        self._series_order("00000004")
        self.assertEqual(self._s("00000004"), (1, 1))
        self.assertFalse(stock_ops.reserve_at_store(self.p1.pk, self.b.pk, 1, series_id="00000004"))
        self.assertEqual(self._s("00000004"), (1, 1))
        self.assertEqual(Stock.available_quantity_at_store(self.p1.pk, self.b.pk), 2)

    def test_repeated_sync_of_reserved_series(self):
        self._series_order("00000004")
        for _ in range(3):
            self._sync({sid: 1 for sid in self.SERIES})
            self.assertEqual(self._s("00000004"), (1, 1))
            self.assertEqual(self._s("00000005"), (1, 0))
        self.assertEqual(Stock.available_quantity_at_store(self.p1.pk, self.b.pk), 2)
        self._all_series_ok()

    def test_complete_then_sync(self):
        before_sale = timezone.now() - timedelta(minutes=1)
        order = self._series_order("00000004")
        self.assertEqual(self._post(order, "sr-done", "closed", "completed").status_code, 200)
        self.assertEqual(self._s("00000004"), (0, 0))
        self._sync({"00000004": 1}, as_of=before_sale)
        self.assertEqual(self._s("00000004"), (0, 0))
        self._sync({"00000004": 0})
        self.assertEqual(self._s("00000004"), (0, 0))
        self._all_series_ok()

    def test_cancel_unfinished_series_order(self):
        order = self._series_order("00000005")
        self.assertEqual(self._post(order, "sr-cancel", "closed", "cancelled").status_code, 200)
        self.assertEqual(self._s("00000005"), (1, 0))
        self.assertFalse(StockMovement.objects.filter(operation=StockMovement.OP_RESTOCK).exists())
        self.assertTrue(stock_ops.reserve_at_store(self.p1.pk, self.b.pk, 1, series_id="00000005"))

    def test_cancel_completed_series_order_and_repeat(self):
        order = self._series_order("00000006")
        self.assertEqual(self._post(order, "sr-c-done", "closed", "completed").status_code, 200)
        self.assertEqual(self._s("00000006"), (0, 0))
        for event_id in ("sr-c-cancel", "sr-c-cancel", "sr-c-cancel-2"):
            self.assertEqual(self._post(order, event_id, "closed", "cancelled").status_code, 200)
        self.assertEqual(self._s("00000006"), (1, 0))
        restock = StockMovement.objects.get(operation=StockMovement.OP_RESTOCK, order=order)
        self.assertEqual((restock.onec_series_id, restock.store_id, restock.quantity), ("00000006", self.b.pk, 1))
        self._all_series_ok()

    def test_return_already_in_snapshot_does_not_double_series(self):
        order = self._series_order("00000004")
        self.assertEqual(self._post(order, "sr-d-done", "closed", "completed").status_code, 200)
        # 1С провела возврат, снимок после него пришёл раньше события отмены.
        self._sync({"00000004": 1}, as_of=timezone.now() + timedelta(seconds=1))
        self.assertEqual(self._s("00000004"), (1, 0))
        with self.assertLogs("apps.stores.stock_ops", level="WARNING") as logs:
            self.assertEqual(self._post(order, "sr-d-cancel", "closed", "cancelled").status_code, 200)
        self.assertIn("series_already_in_stock", "".join(logs.output))
        self.assertEqual(self._s("00000004"), (1, 0))
        order.refresh_from_db()
        self.assertTrue(order.is_cancelled())
        self._all_series_ok()

    def test_snapshot_with_net_return_caps_series_at_one(self):
        order = self._series_order("00000004")
        deduction = self._complete_series(order)
        self.assertEqual(self._post(order, "sr-n-cancel", "closed", "cancelled").status_code, 200)
        self.assertEqual(self._s("00000004"), (1, 0))
        StockMovement.objects.filter(operation=StockMovement.OP_RESTOCK, order=order).update(
            created_at=deduction.created_at + timedelta(minutes=2)
        )
        # Снимок после продажи и возврата в 1С (1), но до возврата в Ringoo: нетто -1.
        with self.assertLogs("apps.stores.stock_ops", level="WARNING") as logs:
            self._sync({"00000004": 1}, as_of=deduction.created_at + timedelta(minutes=1))
        self.assertIn("series_quantity_capped", "".join(logs.output))
        self.assertEqual(self._s("00000004"), (1, 0))
        self._all_series_ok()

    def _complete_series(self, order):
        self.assertEqual(self._post(order, f"done-{order.pk}", "closed", "completed").status_code, 200)
        return self._deductions(order).get()

    def test_series_quantity_two_is_never_written(self):
        with self.assertLogs("apps.stores.stock_ops", level="WARNING"):
            self._sync({"00000004": 2})
        self.assertEqual(self._s("00000004"), (1, 0))
        with self.assertLogs("apps.stores.stock_ops", level="WARNING"):
            stock_ops.restock_at_store(self.p1.pk, self.b.pk, 1, series_id="00000005", idempotency_key="sr-x-1")
        self.assertEqual(self._s("00000005"), (1, 0))
        Stock.objects.filter(product=self.p1, store=self.b, onec_series_id="00000006").update(quantity=0)
        with self.assertLogs("apps.stores.stock_ops", level="WARNING"):
            stock_ops.restock_at_store(self.p1.pk, self.b.pk, 2, series_id="00000006", idempotency_key="sr-x-2")
        self.assertEqual(self._s("00000006"), (1, 0))
        row = Stock.objects.get(product=self.p1, store=self.b, onec_series_id="00000004")
        with self.assertRaises(ValueError):
            stock_ops.apply_quantity_correction(row, new_quantity=2)
        self.assertEqual(self._s("00000004"), (1, 0))
        self._all_series_ok()

    def test_non_serial_rows_are_not_capped(self):
        stock_ops.restock_at_store(self.p2.pk, self.b.pk, 3, idempotency_key="ns-restock")
        self.assertEqual(self._qr(self.p2, self.b), (8, 0))
        self._batch_plain(12)
        self.assertEqual(self._qr(self.p2, self.b), (12, 0))

    def _batch_plain(self, qty):
        stock_ops.apply_onec_stock_upserts_batch(
            [stock_ops.OnecStockUpsertItem(self.p2.pk, self.b.pk, "", "", qty)],
            run_id=f"ns-{uuid.uuid4().hex}",
            snapshot_as_of=timezone.now(),
        )


class NoBonusTests(_Lifecycle):
    def test_no_bonus_on_any_onec_transition(self):
        self.assertFalse(settings.BONUS_ENABLED)
        user = get_user_model().objects.create_user(phone="79005557777", password="pass12345")
        order = self._three_store_order(status=Order.STATUS_NEW, user=user)
        for event_id, status, result in (
            ("lc-b-proc", "processing", None),
            ("lc-b-ready", "ready", None),
            ("lc-b-done", "closed", "completed"),
        ):
            self.assertEqual(self._post(order, event_id, status, result).status_code, 200)
        order.refresh_from_db()
        self.assertEqual(order.bonus_earned, 0)
        self.assertFalse(BonusTransaction.objects.exists())
