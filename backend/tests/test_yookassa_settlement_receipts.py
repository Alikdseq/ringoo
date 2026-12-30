"""Второй чек ЮKassa: зачёт предоплаты после closed+completed. Без реальных запросов."""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from apps.orders.models import Order, OrderItem
from apps.orders.services.transitions import transition_order_status
from apps.payments.models import Payment, SettlementReceipt
from apps.payments.settlement import (
    ensure_settlement_receipt_operation,
    reconcile_settlement_receipts,
    send_settlement_receipt,
)
from apps.payments.yookassa_receipt import build_payment_receipt, build_settlement_receipt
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
    YOOKASSA_RECEIPT_VAT_CODE="9",
    YOOKASSA_RECEIPT_SETTLEMENT_VAT_CODE="7",
    YOOKASSA_RECEIPT_PAYMENT_MODE="full_prepayment",
    YOOKASSA_RECEIPT_PAYMENT_SUBJECT="commodity",
    YOOKASSA_RECEIPT_MEASURE="piece",
    ONE_C_INCOMING_TOKEN="test-onec-inbound-token-32chars-xx",
)

URL = "/api/v1/integrations/1c/orders/status/"


def _order(*, delivery=Order.DELIVERY_PICKUP):
    cat = Category.objects.create(title="Cat", slug=f"sc-{Category.objects.count()}")
    product = Product.objects.create(
        title="Phone",
        slug=f"sp-{Product.objects.count()}",
        price=Decimal("1000.00"),
        category=cat,
        is_active=True,
    )
    store = Store.objects.create(name="S", slug=f"ss-{Store.objects.count()}", address="a", city="c")
    Stock.objects.create(product=product, store=store, quantity=10)
    order = Order.objects.create(
        full_name="Иван Иванов",
        phone="79001112233",
        email="buyer@example.com",
        delivery_type=delivery,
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
        merchant_order_number=f"st-{Payment.objects.count()}",
        yookassa_payment_id=f"yk-st-{Payment.objects.count()}",
        receipt_snapshot=first,
        receipt_registration="succeeded",
    )
    return order, payment


def _remote(payment, status="succeeded"):
    return {
        "id": "rt-settle-1",
        "type": "payment",
        "payment_id": payment.yookassa_payment_id,
        "status": status,
        "items": [{"payment_mode": "full_payment"}],
        "settlements": [{"type": "prepayment", "amount": {"value": "1000.00", "currency": "RUB"}}],
    }


@override_settings(**YK)
class SettlementReceiptTests(TestCase):
    def test_first_receipt_is_full_prepayment_and_uses_configured_vat(self):
        order, _payment = _order()
        receipt = build_payment_receipt(order, order.total_amount)
        self.assertEqual(receipt["items"][0]["payment_mode"], "full_prepayment")
        self.assertEqual(receipt["items"][0]["vat_code"], 9)

    def test_settlement_payload_offsets_prepayment_without_new_charge(self):
        order, payment = _order()
        payload = build_settlement_receipt(
            first_receipt=payment.receipt_snapshot,
            payment_id=payment.yookassa_payment_id,
            payment_amount=payment.amount,
        )
        self.assertEqual(payload["type"], "payment")
        self.assertEqual(payload["payment_id"], payment.yookassa_payment_id)
        self.assertTrue(payload["send"])
        self.assertEqual(payload["items"][0]["payment_mode"], "full_payment")
        self.assertEqual(payload["items"][0]["vat_code"], 7)
        self.assertEqual(payload["settlements"][0]["type"], "prepayment")
        self.assertEqual(payload["settlements"][0]["amount"]["value"], "1000.00")
        self.assertNotIn("amount", payload)
        total = Decimal(payload["items"][0]["amount"]["value"]) * payload["items"][0]["quantity"]
        self.assertEqual(total, payment.amount)

    def test_ready_and_processing_do_not_create_settlement(self):
        order, _payment = _order()
        order.status = Order.STATUS_PROCESSING
        order.save(update_fields=["status"])
        transition_order_status(order, Order.STATUS_READY, reason="test")
        self.assertFalse(SettlementReceipt.objects.filter(order=order).exists())
        client = APIClient()
        for event_id, status in (("proc-1", "processing"), ("ready-1", "ready")):
            Order.objects.filter(pk=order.pk).update(status=Order.STATUS_NEW if status == "processing" else Order.STATUS_PROCESSING)
            response = client.post(
                URL,
                {"event_id": event_id, "order_number": order.order_number, "status": status},
                format="json",
                HTTP_X_ONEC_TOKEN=YK["ONE_C_INCOMING_TOKEN"],
            )
            self.assertIn(response.status_code, (200, 409))
            self.assertFalse(SettlementReceipt.objects.filter(order=order).exists())

    def _complete(self, order, event_id):
        client = APIClient()
        return client.post(
            URL,
            {
                "event_id": event_id,
                "order_number": order.order_number,
                "status": "closed",
                "result": "completed",
            },
            format="json",
            HTTP_X_ONEC_TOKEN=YK["ONE_C_INCOMING_TOKEN"],
        )

    @patch("apps.payments.settlement.YooKassaClient")
    def test_pickup_completed_creates_one_settlement(self, MockClient):
        order, payment = _order(delivery=Order.DELIVERY_PICKUP)
        api = MockClient.return_value
        api.create_receipt.return_value = _remote(payment)
        api.list_receipts.return_value = {"items": []}
        with self.captureOnCommitCallbacks(execute=True):
            response = self._complete(order, "done-pickup")
        self.assertEqual(response.status_code, 200)
        receipt = SettlementReceipt.objects.get(order=order)
        self.assertEqual(receipt.onec_event_id, "done-pickup")
        self.assertEqual(receipt.status, SettlementReceipt.STATUS_SUCCEEDED)
        self.assertEqual(receipt.receipt_snapshot["settlements"][0]["type"], "prepayment")
        self.assertEqual(api.create_receipt.call_count, 1)
        self.assertEqual(api.create_receipt.call_args.kwargs["idempotence_key"], receipt.idempotence_key)
        payment.refresh_from_db()
        self.assertEqual(payment.status, Payment.STATUS_PAID)
        self.assertEqual(Payment.objects.filter(order=order).count(), 1)

    @patch("apps.payments.settlement.YooKassaClient")
    def test_delivery_completed_creates_settlement(self, MockClient):
        order, payment = _order(delivery=Order.DELIVERY_DELIVERY)
        api = MockClient.return_value
        api.create_receipt.return_value = _remote(payment)
        api.list_receipts.return_value = {"items": []}
        with self.captureOnCommitCallbacks(execute=True):
            response = self._complete(order, "done-delivery")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(SettlementReceipt.objects.filter(order=order).count(), 1)

    @patch("apps.payments.settlement.YooKassaClient")
    def test_duplicate_event_and_new_event_do_not_duplicate_receipt(self, MockClient):
        order, payment = _order()
        api = MockClient.return_value
        api.create_receipt.return_value = _remote(payment)
        api.list_receipts.return_value = {"items": []}
        with self.captureOnCommitCallbacks(execute=True):
            first = self._complete(order, "done-1")
            second = self._complete(order, "done-1")
            third = self._complete(order, "done-2")
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        self.assertIn(third.status_code, (200, 409))
        self.assertEqual(SettlementReceipt.objects.filter(order=order).count(), 1)
        self.assertEqual(api.create_receipt.call_count, 1)

    def test_cancelled_order_does_not_create_settlement(self):
        order, _payment = _order()
        client = APIClient()
        response = client.post(
            URL,
            {
                "event_id": "cancel-1",
                "order_number": order.order_number,
                "status": "closed",
                "result": "cancelled",
            },
            format="json",
            HTTP_X_ONEC_TOKEN=YK["ONE_C_INCOMING_TOKEN"],
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(SettlementReceipt.objects.filter(order=order).exists())

    @patch("apps.payments.settlement.YooKassaClient")
    def test_timeout_retries_same_key_and_does_not_create_payment(self, MockClient):
        order, payment = _order()
        api = MockClient.return_value
        api.list_receipts.return_value = {"items": []}
        api.create_receipt.side_effect = YooKassaError("timeout", code="yookassa_unreachable")
        with self.captureOnCommitCallbacks(execute=True):
            transition_order_status(order, Order.STATUS_CLOSED, closure_result=Order.CLOSURE_COMPLETED, reason="test")
        receipt = SettlementReceipt.objects.get(order=order)
        key = receipt.idempotence_key
        self.assertEqual(receipt.status, SettlementReceipt.STATUS_PENDING)
        self.assertTrue(receipt.ambiguous)
        api.create_receipt.side_effect = None
        api.create_receipt.return_value = _remote(payment)
        SettlementReceipt.objects.filter(pk=receipt.pk).update(next_attempt_at=None)
        send_settlement_receipt(str(receipt.pk), client=api)
        receipt.refresh_from_db()
        self.assertEqual(receipt.idempotence_key, key)
        self.assertEqual(receipt.status, SettlementReceipt.STATUS_SUCCEEDED)
        self.assertEqual(api.create_receipt.call_args.kwargs["idempotence_key"], key)
        self.assertEqual(Payment.objects.filter(order=order).count(), 1)

    @patch("apps.payments.settlement.YooKassaClient")
    def test_lost_response_adopts_existing_receipt(self, MockClient):
        order, payment = _order()
        api = MockClient.return_value
        api.create_receipt.side_effect = YooKassaError("timeout", code="yookassa_unreachable")
        api.list_receipts.return_value = {"items": [_remote(payment, status="pending")]}
        with self.captureOnCommitCallbacks(execute=True):
            transition_order_status(order, Order.STATUS_CLOSED, closure_result=Order.CLOSURE_COMPLETED, reason="test")
        receipt = SettlementReceipt.objects.get(order=order)
        self.assertEqual(receipt.yookassa_receipt_id, "rt-settle-1")
        self.assertEqual(receipt.external_status, "pending")
        self.assertEqual(api.create_receipt.call_count, 1)

    @patch("apps.payments.settlement.YooKassaClient")
    def test_ambiguous_does_not_post_again(self, MockClient):
        order, payment = _order()
        receipt = ensure_settlement_receipt_operation(
            Order.objects.get(pk=order.pk)
        )
        # Заказ ещё ready — операция не создаётся.
        self.assertIsNone(receipt)
        Order.objects.filter(pk=order.pk).update(
            status=Order.STATUS_CLOSED,
            closure_result=Order.CLOSURE_COMPLETED,
        )
        order.refresh_from_db()
        created = ensure_settlement_receipt_operation(order)
        SettlementReceipt.objects.filter(pk=created.pk).update(
            status=SettlementReceipt.STATUS_AMBIGUOUS,
            ambiguous=True,
            attempts=8,
        )
        api = MockClient.return_value
        api.list_receipts.return_value = {"items": []}
        api.get_receipt.return_value = {}
        send_settlement_receipt(str(created.pk), client=api)
        created.refresh_from_db()
        self.assertEqual(created.status, SettlementReceipt.STATUS_AMBIGUOUS)
        api.create_receipt.assert_not_called()

    def test_parallel_ensure_keeps_single_operation(self):
        order, _payment = _order()
        Order.objects.filter(pk=order.pk).update(
            status=Order.STATUS_CLOSED,
            closure_result=Order.CLOSURE_COMPLETED,
        )
        order.refresh_from_db()
        first = ensure_settlement_receipt_operation(order, onec_event_id="a")
        second = ensure_settlement_receipt_operation(order, onec_event_id="b")
        self.assertEqual(first.pk, second.pk)
        self.assertEqual(SettlementReceipt.objects.filter(order=order).count(), 1)

    def test_missing_settlement_vat_does_not_send(self):
        order, _payment = _order()
        Order.objects.filter(pk=order.pk).update(
            status=Order.STATUS_CLOSED,
            closure_result=Order.CLOSURE_COMPLETED,
        )
        order.refresh_from_db()
        with override_settings(YOOKASSA_RECEIPT_SETTLEMENT_VAT_CODE=""):
            receipt = ensure_settlement_receipt_operation(order)
        self.assertEqual(receipt.status, SettlementReceipt.STATUS_PENDING)
        self.assertEqual(receipt.receipt_snapshot, {})
        self.assertEqual(receipt.error_code, "receipt_tax_settings_missing")

    @patch("apps.payments.settlement.YooKassaClient")
    def test_permanent_api_error_is_failed(self, MockClient):
        order, payment = _order()
        api = MockClient.return_value
        api.list_receipts.return_value = {"items": []}
        api.create_receipt.side_effect = YooKassaError(
            "bad receipt",
            code="yookassa_http_error",
            http_status=400,
        )
        with self.captureOnCommitCallbacks(execute=True):
            transition_order_status(order, Order.STATUS_CLOSED, closure_result=Order.CLOSURE_COMPLETED, reason="test")
        receipt = SettlementReceipt.objects.get(order=order)
        self.assertEqual(receipt.status, SettlementReceipt.STATUS_FAILED)
        reconcile_settlement_receipts(limit=10, client=api)
        self.assertEqual(api.create_receipt.call_count, 1)

    @patch("apps.payments.settlement.YooKassaClient")
    def test_refunded_payment_does_not_get_settlement(self, MockClient):
        order, payment = _order()
        payment.status = Payment.STATUS_REFUNDED
        payment.save(update_fields=["status"])
        Order.objects.filter(pk=order.pk).update(payment_status=Order.PAYMENT_STATUS_REFUNDED)
        order.refresh_from_db()
        with self.captureOnCommitCallbacks(execute=True):
            transition_order_status(order, Order.STATUS_CLOSED, closure_result=Order.CLOSURE_COMPLETED, reason="test")
        self.assertFalse(SettlementReceipt.objects.filter(order=order).exists())
        MockClient.assert_not_called()
