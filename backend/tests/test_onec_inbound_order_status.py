"""Входящие события 1С: статус заказа и оплата в магазине."""

from __future__ import annotations

from decimal import Decimal
from unittest import mock

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase, override_settings

from rest_framework.test import APIClient

from apps.admin_api.permissions import RINGOO_GROUP_ORDERS
from apps.orders.models import OneCInboundEvent, OneCOperation, Order, OrderItem
from apps.orders.services import (
    OrderCancelError,
    cancel_order_and_release_stock,
    confirm_order_transfer_arrival,
    customer_may_cancel_order,
)
from apps.orders.services.transitions import OrderTransitionError, transition_order_status
from apps.payments.models import Payment, PaymentRefund
from apps.products.models import Category, Product
from apps.returns.models import MoneyRefund
from apps.stores.models import Stock, StockMovement, Store
from apps.users.admin_mfa import issue_tokens_with_admin_mfa
from integrations.onec.orders import INTERNAL_WAREHOUSE_SLUG
from tests.test_stage5_vatutina_transfer import _order_payload, _stock

User = get_user_model()

URL = "/api/v1/integrations/1c/orders/status/"
TOKEN = "test-onec-inbound-token-32chars-xx"


def _auth():
    return {"HTTP_X_ONEC_TOKEN": TOKEN}


class _InboundBase(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.store = Store.objects.create(
            name="Test Store",
            slug="test-store",
            address="Addr",
            city="City",
            is_active=True,
        )
        cat = Category.objects.create(title="Phones", slug="phones")
        self.product = Product.objects.create(
            title="Phone",
            slug="phone",
            category=cat,
            price=Decimal("25990.00"),
            is_active=True,
        )
        self.order = Order.objects.create(
            order_number="ORD-20261109-aaaa01",
            full_name="Test User",
            phone="+79001234567",
            delivery_type=Order.DELIVERY_PICKUP,
            store=self.store,
            payment_type=Order.PAYMENT_CASH,
            status=Order.STATUS_NEW,
            payment_status=Order.PAYMENT_STATUS_UNPAID,
            total_amount=Decimal("25990.00"),
            consent_personal_data=True,
        )

    def _add_reserved_item(self, qty=1):
        """Позиция с собственным резервом оформления, как после checkout."""
        from apps.stores import stock_ops
        from integrations.onec.orders import CHECKOUT_RESERVE_REASON, link_checkout_reservation

        Stock.objects.get_or_create(
            product=self.product, store=self.store, onec_series_id="", defaults={"quantity": 5}
        )
        item = OrderItem.objects.create(
            order=self.order,
            product=self.product,
            product_title=self.product.title,
            quantity=qty,
            price=Decimal("25990.00"),
            item_total=Decimal("25990.00") * qty,
            source_store=self.store,
        )
        key = f"reserve:checkout:test-{item.pk}"
        self.assertTrue(
            stock_ops.reserve_at_store(
                self.product.pk, self.store.pk, qty, idempotency_key=key, reason=CHECKOUT_RESERVE_REASON
            )
        )
        link_checkout_reservation(self.order, item, key)
        return item


@override_settings(ONE_C_INCOMING_TOKEN=TOKEN)
class OneCInboundOrderStatusTests(_InboundBase):
    def test_unauthorized_without_token(self):
        r = self.client.post(URL, {"event_id": "e1", "order_number": self.order.order_number}, format="json")
        self.assertEqual(r.status_code, 401)

    @override_settings(ONE_C_INCOMING_TOKEN="")
    def test_disabled_without_env_token(self):
        r = self.client.post(
            URL,
            {
                "event_id": "e-disabled",
                "order_number": self.order.order_number,
                "status": "processing",
            },
            format="json",
            **_auth(),
        )
        self.assertEqual(r.status_code, 503)

    def test_invalid_json_object(self):
        r = self.client.post(URL, ["not", "object"], format="json", **_auth())
        self.assertEqual(r.status_code, 400)

    def test_order_not_found(self):
        r = self.client.post(
            URL,
            {
                "event_id": "e-404",
                "order_number": "ORD-MISSING",
                "status": "processing",
            },
            format="json",
            **_auth(),
        )
        self.assertEqual(r.status_code, 404)
        self.assertEqual(r.data["error"], "order_not_found")

    def test_new_to_processing(self):
        r = self.client.post(
            URL,
            {
                "event_id": "e-proc",
                "order_number": self.order.order_number,
                "status": "processing",
                "source": "1c",
            },
            format="json",
            **_auth(),
        )
        self.assertEqual(r.status_code, 200)
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, Order.STATUS_PROCESSING)

    def test_processing_to_ready(self):
        self._add_reserved_item()
        self.order.status = Order.STATUS_PROCESSING
        self.order.save(update_fields=["status"])
        r = self.client.post(
            URL,
            {
                "event_id": "e-ready",
                "order_number": self.order.order_number,
                "status": "ready",
            },
            format="json",
            **_auth(),
        )
        self.assertEqual(r.status_code, 200)
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, Order.STATUS_READY)

    def test_close_completed(self):
        self.order.status = Order.STATUS_READY
        self.order.save(update_fields=["status"])
        r = self.client.post(
            URL,
            {
                "event_id": "e-done",
                "order_number": self.order.order_number,
                "status": "closed",
                "result": "completed",
            },
            format="json",
            **_auth(),
        )
        self.assertEqual(r.status_code, 200)
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, Order.STATUS_CLOSED)
        self.assertEqual(self.order.closure_result, Order.CLOSURE_COMPLETED)

    @mock.patch("apps.orders.tasks.enqueue_order_cancel")
    def test_cancel_skips_outbound_onec(self, enqueue_cancel):
        self.order.status = Order.STATUS_PROCESSING
        self.order.save(update_fields=["status"])
        r = self.client.post(
            URL,
            {
                "event_id": "e-cancel",
                "order_number": self.order.order_number,
                "status": "closed",
                "result": "cancelled",
            },
            format="json",
            **_auth(),
        )
        self.assertEqual(r.status_code, 200)
        self.order.refresh_from_db()
        self.assertTrue(self.order.is_cancelled())
        enqueue_cancel.assert_not_called()

    def test_cash_payment(self):
        r = self.client.post(
            URL,
            {
                "event_id": "e-pay-cash",
                "order_number": self.order.order_number,
                "payment": {
                    "status": "paid",
                    "method": "cash",
                    "amount": "25990.00",
                    "currency": "RUB",
                    "payment_reference": "PAY-1",
                },
            },
            format="json",
            **_auth(),
        )
        self.assertEqual(r.status_code, 200)
        self.order.refresh_from_db()
        self.assertEqual(self.order.payment_status, Order.PAYMENT_STATUS_PAID)
        # Инструкция 1С: оплата на кассе не меняет paid документа и не переотправляет заказ.
        self.assertFalse(self.order.onec_paid)

    def test_card_on_pickup_payment(self):
        self.order.payment_type = Order.PAYMENT_CARD_ON_DELIVERY
        self.order.save(update_fields=["payment_type"])
        r = self.client.post(
            URL,
            {
                "event_id": "e-pay-card",
                "order_number": self.order.order_number,
                "payment": {
                    "status": "paid",
                    "method": "card_on_pickup",
                    "amount": "25990.00",
                    "currency": "RUB",
                },
            },
            format="json",
            **_auth(),
        )
        self.assertEqual(r.status_code, 200)
        self.order.refresh_from_db()
        self.assertEqual(self.order.payment_status, Order.PAYMENT_STATUS_PAID)

    def test_online_paid_not_reset_by_onec(self):
        self.order.payment_type = Order.PAYMENT_ONLINE
        self.order.payment_status = Order.PAYMENT_STATUS_PAID
        self.order.save(update_fields=["payment_type", "payment_status"])
        Payment.objects.create(
            order=self.order,
            provider=Payment.PROVIDER_YOOKASSA,
            status=Payment.STATUS_PAID,
            amount=Decimal("25990.00"),
            amount_kopecks=2599000,
            merchant_order_number="m-1",
            yookassa_payment_id="yk-1",
        )
        r = self.client.post(
            URL,
            {
                "event_id": "e-online-ok",
                "order_number": self.order.order_number,
                "payment": {
                    "status": "paid",
                    "method": "online",
                    "amount": "25990.00",
                    "currency": "RUB",
                },
            },
            format="json",
            **_auth(),
        )
        self.assertEqual(r.status_code, 200)
        self.order.refresh_from_db()
        self.assertEqual(self.order.payment_status, Order.PAYMENT_STATUS_PAID)
        self.assertEqual(Payment.objects.filter(order=self.order).count(), 1)

    def test_duplicate_event_id(self):
        body = {
            "event_id": "e-dup",
            "order_number": self.order.order_number,
            "status": "processing",
        }
        r1 = self.client.post(URL, body, format="json", **_auth())
        r2 = self.client.post(URL, body, format="json", **_auth())
        self.assertEqual(r1.status_code, 200)
        self.assertEqual(r2.status_code, 200)
        self.assertTrue(r2.data["duplicate"])
        self.assertEqual(OneCInboundEvent.objects.filter(event_id="e-dup").count(), 1)

    def test_invalid_transition(self):
        r = self.client.post(
            URL,
            {
                "event_id": "e-bad",
                "order_number": self.order.order_number,
                "status": "ready",
            },
            format="json",
            **_auth(),
        )
        self.assertEqual(r.status_code, 409)

    def test_amount_mismatch(self):
        r = self.client.post(
            URL,
            {
                "event_id": "e-amt",
                "order_number": self.order.order_number,
                "payment": {
                    "status": "paid",
                    "method": "cash",
                    "amount": "1.00",
                    "currency": "RUB",
                },
            },
            format="json",
            **_auth(),
        )
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.data["error"], "amount_mismatch")

    def test_repeat_payment_idempotent(self):
        body = {
            "event_id": "e-pay-once",
            "order_number": self.order.order_number,
            "payment": {
                "status": "paid",
                "method": "cash",
                "amount": "25990.00",
                "currency": "RUB",
            },
        }
        self.assertEqual(self.client.post(URL, body, format="json", **_auth()).status_code, 200)
        body2 = {**body, "event_id": "e-pay-twice"}
        r = self.client.post(URL, body2, format="json", **_auth())
        self.assertEqual(r.status_code, 200)
        self.order.refresh_from_db()
        self.assertEqual(self.order.payment_status, Order.PAYMENT_STATUS_PAID)

    def test_cannot_change_closed_order(self):
        self.order.status = Order.STATUS_CLOSED
        self.order.closure_result = Order.CLOSURE_COMPLETED
        self.order.save(update_fields=["status", "closure_result"])
        r = self.client.post(
            URL,
            {
                "event_id": "e-reopen",
                "order_number": self.order.order_number,
                "status": "processing",
            },
            format="json",
            **_auth(),
        )
        self.assertEqual(r.status_code, 409)


@override_settings(ONE_C_INCOMING_TOKEN=TOKEN)
class OneCStatusContractTests(_InboundBase):
    """Ringoo_Status_API (инструкция 1С): без payment, event_id = UUID, повтор с тем же event_id."""

    def _post(self, event_id, status, result=None):
        body = {"order_number": self.order.order_number, "status": status, "event_id": event_id}
        if result:
            body["result"] = result
        return self.client.post(URL, body, format="json", **_auth())

    def _set(self, **fields):
        for k, v in fields.items():
            setattr(self.order, k, v)
        self.order.save(update_fields=list(fields))

    def test_full_flow_without_payment(self):
        self._add_reserved_item()
        for event_id, status, result in (
            ("bc8d907a-8303-4ee6-963c-75e32217bca1", "processing", None),
            ("bc8d907a-8303-4ee6-963c-75e32217bca2", "ready", None),
            ("bc8d907a-8303-4ee6-963c-75e32217bca3", "closed", "completed"),
        ):
            r = self._post(event_id, status, result)
            self.assertEqual(r.status_code, 200, r.data)
            self.assertIs(r.data["success"], True)
            self.assertEqual(r.data["order_number"], self.order.order_number)
            self.assertEqual(r.data["order_status"], status)
            self.assertIs(r.data["duplicate"], False)
        self.order.refresh_from_db()
        self.assertTrue(self.order.is_fulfilled())
        # closed+completed из 1С = выдан и оплачен; способ оплаты прежний, Payment не создаётся.
        self.assertEqual(self.order.payment_status, Order.PAYMENT_STATUS_PAID)
        self.assertEqual(self.order.payment_type, Order.PAYMENT_CASH)
        self.assertFalse(Payment.objects.filter(order=self.order).exists())

    def test_processing_to_completed_without_ready(self):
        self._set(status=Order.STATUS_PROCESSING)
        r = self._post("e-direct-done", "closed", "completed")
        self.assertEqual(r.status_code, 200, r.data)
        self.order.refresh_from_db()
        self.assertTrue(self.order.is_fulfilled())

    def test_repeat_ready_same_event_id_does_not_renotify(self):
        self._add_reserved_item()
        self._set(status=Order.STATUS_PROCESSING)
        with mock.patch("apps.orders.tasks.send_order_ready_notification.delay") as notify:
            with self.captureOnCommitCallbacks(execute=True):
                r1 = self._post("e-ready-once", "ready")
            with self.captureOnCommitCallbacks(execute=True):
                r2 = self._post("e-ready-once", "ready")
        self.assertEqual(r1.status_code, 200)
        self.assertEqual(r2.status_code, 200)
        self.assertIs(r2.data["success"], True)
        self.assertIs(r2.data["duplicate"], True)
        self.assertEqual(r2.data["order_number"], self.order.order_number)
        self.assertEqual(notify.call_count, 1)

    def test_same_event_id_with_other_data_conflict(self):
        self.assertEqual(self._post("e-conflict", "processing").status_code, 200)
        r = self._post("e-conflict", "closed", "cancelled")
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.data["error"], "event_id_conflict")
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, Order.STATUS_PROCESSING)

    def test_ready_without_items_is_rejected(self):
        """Заказ без позиций — резерв подтверждать нечем."""
        self._set(status=Order.STATUS_PROCESSING, transfer_state=Order.TRANSFER_AWAITING_ARRIVAL)
        r = self._post("e-ready-no-lines", "ready")
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.data["error"], "reserve_not_verified")
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, Order.STATUS_PROCESSING)
        self.assertEqual(self.order.transfer_state, Order.TRANSFER_AWAITING_ARRIVAL)
        self.assertIsNone(self.order.transfer_arrived_at)

    def test_cancel_from_new(self):
        r = self._post("e-cancel-new", "closed", "cancelled")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data["closure_result"], "cancelled")
        self.order.refresh_from_db()
        self.assertTrue(self.order.is_cancelled())

    def test_closed_result_cannot_change(self):
        self._set(status=Order.STATUS_CLOSED, closure_result=Order.CLOSURE_COMPLETED)
        r = self._post("e-done-then-cancel", "closed", "cancelled")
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.data["error"], "order_closed")
        self._set(closure_result=Order.CLOSURE_CANCELLED)
        r = self._post("e-cancel-then-done", "closed", "completed")
        self.assertEqual(r.status_code, 409)
        self.order.refresh_from_db()
        self.assertTrue(self.order.is_cancelled())

    def test_repeat_closed_with_new_event_id_is_ok(self):
        self._set(status=Order.STATUS_CLOSED, closure_result=Order.CLOSURE_CANCELLED)
        r = self._post("e-cancel-again", "closed", "cancelled")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertIs(r.data["duplicate"], False)

    def test_closed_without_result(self):
        self._set(status=Order.STATUS_PROCESSING)
        r = self._post("e-no-result", "closed")
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.data["error"], "closure_result_required")

    def test_status_alias_completed_rejected(self):
        r = self._post("e-alias", "completed")
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.data["error"], "invalid_status")

    def test_non_string_fields_are_400(self):
        for body in (
            {"event_id": 123, "order_number": self.order.order_number, "status": "processing"},
            {"event_id": "e-type-1", "order_number": 42, "status": "processing"},
            {"event_id": "e-type-2", "order_number": self.order.order_number, "status": ["processing"]},
            {"event_id": "e-type-3", "order_number": self.order.order_number, "status": "closed", "result": 1},
        ):
            r = self.client.post(URL, body, format="json", **_auth())
            self.assertEqual(r.status_code, 400, body)
            self.assertEqual(r.data["error"], "invalid_field_type")


def _post_status(client, order, event_id, status, result=None):
    body = {"order_number": order.order_number, "status": status, "event_id": event_id}
    if result:
        body["result"] = result
    return client.post(URL, body, format="json", **_auth())


@override_settings(ONE_C_INCOMING_TOKEN=TOKEN, ADMIN_OTP_ENABLED=False)
class OneCInboundCancelTests(_InboundBase):
    """closed/cancelled из 1С: отмена обязательна независимо от оплаты, без возврата денег."""

    def setUp(self):
        super().setUp()
        self.stock = Stock.objects.create(
            product=self.product, store=self.store, quantity=3, reserved_quantity=1, onec_series_id=""
        )
        self.item = OrderItem.objects.create(
            order=self.order,
            product=self.product,
            product_title=self.product.title,
            quantity=1,
            price=Decimal("25990.00"),
            item_total=Decimal("25990.00"),
            source_store=self.store,
        )
        self.order.status = Order.STATUS_PROCESSING
        self.order.save(update_fields=["status"])

    def _make_paid(self):
        self.order.payment_type = Order.PAYMENT_ONLINE
        self.order.payment_status = Order.PAYMENT_STATUS_PAID
        self.order.save(update_fields=["payment_type", "payment_status"])
        return Payment.objects.create(
            order=self.order,
            provider=Payment.PROVIDER_YOOKASSA,
            status=Payment.STATUS_PAID,
            amount=Decimal("25990.00"),
            amount_kopecks=2599000,
            merchant_order_number="m-cancel-1",
            yookassa_payment_id="yk-cancel-1",
        )

    def _release_count(self):
        return StockMovement.objects.filter(
            operation=StockMovement.OP_RELEASE, idempotency_key=f"release:order:{self.order.pk}:item:{self.item.pk}"
        ).count()

    def _cancel(self, event_id):
        with mock.patch("apps.orders.tasks.enqueue_order_cancel") as enqueue_cancel:
            with self.captureOnCommitCallbacks(execute=True):
                r = _post_status(self.client, self.order, event_id, "closed", "cancelled")
        enqueue_cancel.assert_not_called()
        return r

    def test_cancel_unpaid_releases_reserve(self):
        r = self._cancel("e-cnl-unpaid")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual((r.data["order_status"], r.data["closure_result"]), ("closed", "cancelled"))
        self.order.refresh_from_db()
        self.assertTrue(self.order.is_cancelled())
        self.assertEqual(self.order.payment_status, Order.PAYMENT_STATUS_UNPAID)
        self.stock.refresh_from_db()
        self.assertEqual(self.stock.reserved_quantity, 0)
        self.assertEqual(self.stock.quantity, 3)
        self.assertEqual(self._release_count(), 1)

    def test_cancel_paid_order_keeps_paid_without_refund(self):
        payment = self._make_paid()
        with (
            mock.patch("integrations.yookassa.client.YooKassaClient.create_refund") as yk_refund,
            mock.patch("apps.returns.services.initiate_money_refund") as money_refund,
        ):
            r = self._cancel("e-cnl-paid")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data["closure_result"], "cancelled")
        self.assertEqual(r.data["payment_status"], Order.PAYMENT_STATUS_PAID)
        self.order.refresh_from_db()
        self.assertTrue(self.order.is_cancelled())
        self.assertEqual(self.order.payment_status, Order.PAYMENT_STATUS_PAID)
        self.assertEqual(self.order.onec_sync_status, Order.ONEC_SYNC_CANCELLED)
        payment.refresh_from_db()
        self.assertEqual(payment.status, Payment.STATUS_PAID)
        yk_refund.assert_not_called()
        money_refund.assert_not_called()
        self.assertEqual(PaymentRefund.objects.count(), 0)
        self.assertEqual(MoneyRefund.objects.count(), 0)
        self.stock.refresh_from_db()
        self.assertEqual(self.stock.reserved_quantity, 0)
        self.assertEqual(self._release_count(), 1)
        self.assertEqual(OneCOperation.objects.filter(order=self.order).count(), 0)

    def test_repeat_cancel_has_no_side_effects(self):
        self._make_paid()
        self.assertEqual(self._cancel("e-cnl-rep").status_code, 200)
        movements = StockMovement.objects.count()
        updated_at = Order.objects.get(pk=self.order.pk).updated_at

        dup = self._cancel("e-cnl-rep")
        self.assertEqual(dup.status_code, 200)
        self.assertIs(dup.data["duplicate"], True)
        again = self._cancel("e-cnl-rep-2")
        self.assertEqual(again.status_code, 200, again.data)
        self.assertIs(again.data["duplicate"], False)

        self.assertEqual(StockMovement.objects.count(), movements)
        self.assertEqual(self._release_count(), 1)
        self.stock.refresh_from_db()
        self.assertEqual(self.stock.reserved_quantity, 0)
        self.assertEqual(OneCOperation.objects.filter(order=self.order).count(), 0)
        order = Order.objects.get(pk=self.order.pk)
        self.assertEqual(order.updated_at, updated_at)
        self.assertEqual(order.payment_status, Order.PAYMENT_STATUS_PAID)
        self.assertEqual(OneCInboundEvent.objects.filter(order=self.order).count(), 2)

    def test_conflicting_event_id_after_cancel(self):
        self.assertEqual(self._cancel("e-cnl-conf").status_code, 200)
        r = _post_status(self.client, self.order, "e-cnl-conf", "closed", "completed")
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.data["error"], "event_id_conflict")
        self.order.refresh_from_db()
        self.assertTrue(self.order.is_cancelled())

    def test_paid_cancel_still_forbidden_outside_onec_inbound(self):
        self._make_paid()
        with self.assertRaises(OrderCancelError) as ctx:
            cancel_order_and_release_stock(Order.objects.get(pk=self.order.pk), reason="t")
        self.assertEqual(ctx.exception.code, "paid_order_cancel_forbidden")
        with self.assertRaises(OrderCancelError):
            transition_order_status(Order.objects.get(pk=self.order.pk), "cancelled", reason="t")
        self.assertFalse(customer_may_cancel_order(Order.objects.get(pk=self.order.pk)))

        owner = User.objects.create_user(phone="79005550001", password="pass12345")
        Order.objects.filter(pk=self.order.pk).update(user=owner)
        customer = APIClient()
        customer.force_authenticate(user=owner)
        r = customer.post(f"/api/v1/orders/{self.order.pk}/cancel/", {}, format="json")
        self.assertEqual(r.status_code, 400, r.content)
        self.assertEqual(r.json()["code"], "paid_order_cancel_forbidden")

        Group.objects.get_or_create(name=RINGOO_GROUP_ORDERS)
        staff = User.objects.create_user(phone="79005550002", password="pass12345", is_staff=True)
        staff.groups.add(Group.objects.get(name=RINGOO_GROUP_ORDERS))
        admin = APIClient()
        access, _ = issue_tokens_with_admin_mfa(staff)
        admin.credentials(HTTP_AUTHORIZATION=f"Bearer {access}")
        r = admin.patch(f"/api/v1/admin/orders/{self.order.pk}/", {"status": "cancelled"}, format="json")
        self.assertEqual(r.status_code, 400, r.content)
        self.assertEqual(r.json()["code"], "paid_order_cancel_forbidden")

        order = Order.objects.get(pk=self.order.pk)
        self.assertEqual(order.status, Order.STATUS_PROCESSING)
        self.stock.refresh_from_db()
        self.assertEqual(self.stock.reserved_quantity, 1)


@override_settings(
    ONE_C_INCOMING_TOKEN=TOKEN,
    ADMIN_OTP_ENABLED=False,
    CELERY_TASK_ALWAYS_EAGER=True,
    CACHES={
        "default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"},
        "sessions": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"},
    },
)
class OneCInboundReadyTransferTests(TestCase):
    """ready от 1С и перемещение склад → магазин выдачи (реальный checkout с резервом)."""

    def setUp(self):
        self.client = APIClient()
        # update_or_create: на PostgreSQL эти точки уже засеяны миграциями (slug из pickup_source_priority.json).
        self.vatutina, _ = Store.objects.update_or_create(
            slug="vatutina-33",
            defaults={"name": "Ватутина", "city": "Новосибирск", "address": "ул. Ватутина, 33", "is_active": True,
                      "is_warehouse": False},
        )
        self.tech, _ = Store.objects.update_or_create(
            slug=INTERNAL_WAREHOUSE_SLUG,
            defaults={"name": "Внутренний склад", "city": "Новосибирск", "address": "склад", "is_active": True,
                      "is_warehouse": True},
        )
        cat = Category.objects.create(title="Transfer", slug="inbound-transfer-cat")
        self.product = Product.objects.create(
            title="Phone T", slug="inbound-transfer-phone", price=Decimal("1000.00"), category=cat, is_active=True
        )

    def _checkout(self, *, local=0, tech=2, qty=1):
        if local:
            _stock(self.product, self.vatutina, local)
        _stock(self.product, self.tech, tech)
        resp = APIClient().post(
            "/api/v1/orders/",
            _order_payload(self.vatutina, self.product, qty=qty, total=str(Decimal("1000.00") * qty)),
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        order = Order.objects.get(pk=resp.json()["id"])
        self.assertEqual(order.transfer_state, Order.TRANSFER_AWAITING_ARRIVAL)
        return order

    def _tech(self):
        return Stock.objects.get(product=self.product, store=self.tech)

    def _snapshot(self):
        return (
            list(Stock.objects.order_by("store_id").values_list("store_id", "quantity", "reserved_quantity")),
            StockMovement.objects.count(),
        )

    def _post(self, order, event_id, status, result=None):
        return _post_status(self.client, order, event_id, status, result)

    def test_ready_confirms_transfer_of_this_order_without_stock_changes(self):
        order = self._checkout(local=1, tech=5, qty=3)
        self.assertEqual(self._tech().reserved_quantity, 2)
        self.assertEqual(self._post(order, "t-proc", "processing").status_code, 200)
        before = self._snapshot()

        with mock.patch("apps.orders.tasks.send_order_ready_notification.delay") as notify:
            with self.captureOnCommitCallbacks(execute=True):
                r = self._post(order, "t-ready", "ready")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data["order_status"], "ready")
        order.refresh_from_db()
        self.assertEqual(order.status, Order.STATUS_READY)
        self.assertEqual(order.transfer_state, Order.TRANSFER_ARRIVED)
        self.assertIsNotNone(order.transfer_arrived_at)
        self.assertEqual(self._snapshot(), before)
        notify.assert_called_once()

    def test_repeat_ready_does_not_reconfirm_or_move_stock(self):
        order = self._checkout()
        self._post(order, "t2-proc", "processing")
        self.assertEqual(self._post(order, "t2-ready", "ready").status_code, 200)
        arrived_at = Order.objects.get(pk=order.pk).transfer_arrived_at
        before = self._snapshot()

        with mock.patch("apps.orders.tasks.send_order_ready_notification.delay") as notify:
            with self.captureOnCommitCallbacks(execute=True):
                dup = self._post(order, "t2-ready", "ready")
                again = self._post(order, "t2-ready-2", "ready")
        self.assertIs(dup.data["duplicate"], True)
        self.assertEqual(again.status_code, 200, again.data)
        self.assertIs(again.data["duplicate"], False)
        notify.assert_not_called()
        self.assertEqual(Order.objects.get(pk=order.pk).transfer_arrived_at, arrived_at)
        self.assertEqual(self._snapshot(), before)

    def test_ready_after_staff_confirmed_arrival(self):
        order = self._checkout()
        self._post(order, "t3-proc", "processing")
        confirm_order_transfer_arrival(order)
        arrived_at = Order.objects.get(pk=order.pk).transfer_arrived_at
        before = self._snapshot()

        r = self._post(order, "t3-ready", "ready")
        self.assertEqual(r.status_code, 200, r.data)
        order.refresh_from_db()
        self.assertEqual(order.status, Order.STATUS_READY)
        self.assertEqual(order.transfer_arrived_at, arrived_at)
        self.assertEqual(self._snapshot(), before)

    def test_ready_from_new_does_not_confirm_transfer(self):
        order = self._checkout()
        r = self._post(order, "t4-ready", "ready")
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.data["error"], "invalid_transition")
        order.refresh_from_db()
        self.assertEqual(order.status, Order.STATUS_NEW)
        self.assertEqual(order.transfer_state, Order.TRANSFER_AWAITING_ARRIVAL)
        self.assertIsNone(order.transfer_arrived_at)

    def test_ready_rejected_when_source_reserve_short(self):
        order = self._checkout(tech=5, qty=2)
        self._post(order, "t5-proc", "processing")
        Stock.objects.filter(pk=self._tech().pk).update(reserved_quantity=1)

        r = self._post(order, "t5-ready", "ready")
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.data["error"], "reserve_not_verified")
        order.refresh_from_db()
        self.assertEqual(order.status, Order.STATUS_PROCESSING)
        self.assertEqual(order.transfer_state, Order.TRANSFER_AWAITING_ARRIVAL)
        self.assertFalse(OneCInboundEvent.objects.filter(event_id="t5-ready").exists())

    def test_ready_rejected_when_transfer_reserve_released(self):
        order = self._checkout()
        self._post(order, "t6-proc", "processing")
        item = order.items.get()
        from apps.stores import stock_ops

        stock_ops.release_at_store(
            self.product.pk,
            self.tech.pk,
            1,
            idempotency_key=f"release:order:{order.pk}:item:{item.pk}",
            order_id=order.pk,
            order_item_id=item.pk,
            reason="test_release",
        )
        r = self._post(order, "t6-ready", "ready")
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.data["error"], "reserve_not_verified")
        order.refresh_from_db()
        self.assertEqual(order.status, Order.STATUS_PROCESSING)
        self.assertEqual(order.transfer_state, Order.TRANSFER_AWAITING_ARRIVAL)

    def test_admin_ready_still_blocked_until_arrival(self):
        order = self._checkout()
        transition_order_status(order, Order.STATUS_PROCESSING, reason="t")
        with self.assertRaises(OrderTransitionError) as ctx:
            transition_order_status(order, Order.STATUS_READY, reason="admin")
        self.assertEqual(ctx.exception.code, "transfer_awaiting_arrival")

        Group.objects.get_or_create(name=RINGOO_GROUP_ORDERS)
        staff = User.objects.create_user(phone="79005550003", password="pass12345", is_staff=True)
        staff.groups.add(Group.objects.get(name=RINGOO_GROUP_ORDERS))
        admin = APIClient()
        access, _ = issue_tokens_with_admin_mfa(staff)
        admin.credentials(HTTP_AUTHORIZATION=f"Bearer {access}")
        r = admin.patch(f"/api/v1/admin/orders/{order.pk}/", {"status": "ready"}, format="json")
        self.assertEqual(r.status_code, 400, r.content)
        self.assertEqual(r.json()["code"], "transfer_awaiting_arrival")
        order.refresh_from_db()
        self.assertEqual(order.status, Order.STATUS_PROCESSING)
        self.assertEqual(order.transfer_state, Order.TRANSFER_AWAITING_ARRIVAL)

    def test_completion_after_ready_releases_and_deducts_source_once(self):
        order = self._checkout(tech=2, qty=1)
        self._post(order, "t8-proc", "processing")
        self._post(order, "t8-ready", "ready")
        self.assertEqual(self._tech().reserved_quantity, 1)

        self.assertEqual(self._post(order, "t8-done", "closed", "completed").status_code, 200)
        self.assertEqual(self._post(order, "t8-done-2", "closed", "completed").status_code, 200)
        tech = self._tech()
        self.assertEqual((tech.quantity, tech.reserved_quantity), (1, 0))
        self.assertFalse(Stock.objects.filter(product=self.product, store=self.vatutina).exists())
        item = order.items.get()
        self.assertEqual(item.source_store_id, self.tech.pk)
        self.assertEqual(
            StockMovement.objects.filter(idempotency_key=f"release:order:{order.pk}:item:{item.pk}").count(), 1
        )
        self.assertEqual(
            StockMovement.objects.filter(
                operation=StockMovement.OP_DEDUCTION, order_item=item, store=self.tech
            ).count(),
            1,
        )
