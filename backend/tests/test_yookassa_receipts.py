"""Чеки ЮKassa: receipt собирается из заказа, без реальных запросов."""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase, override_settings

from apps.orders.models import Order, OrderItem
from apps.payments.models import Payment
from apps.payments.services import PaymentError, initiate_online_payment
from apps.payments.yookassa_receipt import build_payment_receipt
from apps.payments.yookassa_service import (
    handle_yookassa_webhook,
    initiate_yookassa_payment,
    sync_payment_from_yookassa,
)
from apps.products.models import Category, Product
from apps.stores.models import Stock, Store

YK = dict(
    YOOKASSA_ENABLED=True,
    YOOKASSA_TEST_MODE=True,
    YOOKASSA_SHOP_ID="shop-test",
    YOOKASSA_SECRET_KEY="test_secret_key_value",
    YOOKASSA_API_URL="https://api.yookassa.ru/v3",
    SBER_ECOM_ENABLED=False,
    YOOKASSA_RECEIPTS_ENABLED=True,
    YOOKASSA_RECEIPT_VAT_CODE="1",
    YOOKASSA_RECEIPT_PAYMENT_MODE="full_prepayment",
    YOOKASSA_RECEIPT_SETTLEMENT_VAT_CODE="1",
    YOOKASSA_RECEIPT_PAYMENT_SUBJECT="commodity",
    YOOKASSA_RECEIPT_MEASURE="piece",
)


def _order(*, email="buyer@example.com", items=None, total=None, bonus="0", delivery="0"):
    cat = Category.objects.create(title="Cat", slug=f"rc-{Category.objects.count()}")
    product = Product.objects.create(
        title="Phone",
        slug=f"rp-{Product.objects.count()}",
        price=Decimal("1000.00"),
        category=cat,
        is_active=True,
    )
    store = Store.objects.create(name="S", slug=f"rs-{Store.objects.count()}", address="a", city="c")
    Stock.objects.create(product=product, store=store, quantity=10)
    rows = items or [("Phone", 1, "1000.00")]
    amount = total if total is not None else str(sum(Decimal(p) * q for _, q, p in rows))
    order = Order.objects.create(
        full_name="Иван Иванов",
        phone="79001112233",
        email=email,
        delivery_type=Order.DELIVERY_PICKUP,
        store=store,
        payment_type=Order.PAYMENT_ONLINE,
        status=Order.STATUS_NEW,
        total_amount=Decimal(amount),
        delivery_cost=Decimal(delivery),
        bonus_used=Decimal(bonus),
        consent_personal_data=True,
    )
    for title, qty, price in rows:
        OrderItem.objects.create(
            order=order,
            product=product,
            product_title=title,
            quantity=qty,
            price=Decimal(price),
            item_total=Decimal(price) * qty,
        )
    return order


def _response(order, payment, status="pending", registration="pending"):
    return {
        "id": "yk-rcpt-1",
        "status": status,
        "amount": {"value": f"{payment.amount:.2f}", "currency": "RUB"},
        "confirmation": {
            "type": "redirect",
            "confirmation_url": "https://yoomoney.ru/checkout/payments/v2/contract?orderId=1",
        },
        "paid": status == "succeeded",
        "test": True,
        "receipt_registration": registration,
        "metadata": {
            "order_id": str(order.id),
            "payment_id": str(payment.id),
            "order_number": order.order_number,
        },
    }


@override_settings(**YK)
class YooKassaReceiptTests(TestCase):
    def test_receipt_uses_order_snapshot_and_unit_price(self):
        order = _order(items=[("Phone", 2, "500.00")], total="1000.00")
        receipt = build_payment_receipt(order, Decimal("1000.00"))
        self.assertEqual(receipt["customer"]["email"], "buyer@example.com")
        self.assertEqual(len(receipt["items"]), 1)
        item = receipt["items"][0]
        self.assertEqual(item["description"], "Phone")
        self.assertEqual(item["quantity"], 2)
        self.assertEqual(item["amount"]["value"], "500.00")
        self.assertEqual(item["vat_code"], 1)
        self.assertEqual(item["payment_mode"], "full_prepayment")
        self.assertEqual(item["payment_subject"], "commodity")
        line_sum = Decimal(item["amount"]["value"]) * Decimal(item["quantity"])
        self.assertEqual(line_sum, Decimal("1000.00"))

    def test_several_items_sum_matches_payment(self):
        order = _order(items=[("Phone", 1, "700.00"), ("Case", 2, "150.00")], total="1000.00")
        receipt = build_payment_receipt(order, order.total_amount)
        total = sum(Decimal(i["amount"]["value"]) * Decimal(i["quantity"]) for i in receipt["items"])
        self.assertEqual(total, Decimal("1000.00"))
        self.assertEqual(len(receipt["items"]), 2)

    def test_missing_email_rejected(self):
        order = _order(email="")
        with self.assertRaises(PaymentError) as ctx:
            build_payment_receipt(order, order.total_amount)
        self.assertEqual(ctx.exception.code, "receipt_email_required")

    def test_missing_tax_settings_rejected(self):
        order = _order()
        with override_settings(YOOKASSA_RECEIPT_VAT_CODE="", YOOKASSA_RECEIPT_PAYMENT_MODE=""):
            with self.assertRaises(PaymentError) as ctx:
                build_payment_receipt(order, order.total_amount)
        self.assertEqual(ctx.exception.code, "receipt_tax_settings_missing")

    def test_missing_payment_subject_rejected(self):
        order = _order()
        with override_settings(YOOKASSA_RECEIPT_PAYMENT_SUBJECT=""):
            with self.assertRaises(PaymentError) as ctx:
                build_payment_receipt(order, order.total_amount)
        self.assertEqual(ctx.exception.code, "receipt_tax_settings_missing")

    def test_total_mismatch_rejected(self):
        order = _order(total="900.00")
        with self.assertRaises(PaymentError) as ctx:
            build_payment_receipt(order, Decimal("900.00"))
        self.assertEqual(ctx.exception.code, "receipt_total_mismatch")

    def test_bonus_rejected(self):
        order = _order(bonus="10.00", total="990.00")
        with self.assertRaises(PaymentError) as ctx:
            build_payment_receipt(order, order.total_amount)
        self.assertEqual(ctx.exception.code, "receipt_bonus_unsupported")

    @patch("apps.payments.yookassa_service.YooKassaClient")
    def test_initiate_sends_receipt_and_stores_snapshot(self, MockClient):
        order = _order()
        api = MockClient.return_value

        def create_payment(**kwargs):
            payment = Payment.objects.get(order=order)
            self.assertIn("receipt", kwargs)
            self.assertEqual(kwargs["receipt"]["items"][0]["amount"]["value"], "1000.00")
            return _response(order, payment)

        api.create_payment.side_effect = create_payment
        result = initiate_yookassa_payment(order, client=api)
        payment = Payment.objects.get(pk=result.payment.pk)
        self.assertEqual(payment.receipt_snapshot["customer"]["email"], "buyer@example.com")
        self.assertEqual(payment.receipt_registration, "pending")
        self.assertEqual(payment.status, Payment.STATUS_REGISTERED)
        self.assertEqual(order.payment_status, Order.PAYMENT_STATUS_UNPAID)

    @patch("apps.payments.yookassa_service.YooKassaClient")
    def test_retry_reuses_snapshot(self, MockClient):
        order = _order()
        api = MockClient.return_value
        calls = []

        def create_payment(**kwargs):
            calls.append(kwargs["receipt"])
            payment = Payment.objects.get(order=order)
            if len(calls) == 1:
                raise __import__("integrations.yookassa.client", fromlist=["YooKassaError"]).YooKassaError(
                    "timeout", code="yookassa_unreachable"
                )
            return _response(order, payment)

        api.create_payment.side_effect = create_payment
        with self.assertRaises(PaymentError):
            initiate_yookassa_payment(order, client=api)
        payment = Payment.objects.get(order=order)
        self.assertTrue(payment.receipt_snapshot)
        initiate_yookassa_payment(order, client=api)
        self.assertEqual(calls[0], calls[1])
        self.assertEqual(api.create_payment.call_count, 2)

    @patch("apps.payments.yookassa_service.YooKassaClient")
    def test_changed_order_does_not_resend_different_receipt(self, MockClient):
        order = _order()
        api = MockClient.return_value

        def create_payment(**kwargs):
            raise __import__("integrations.yookassa.client", fromlist=["YooKassaError"]).YooKassaError(
                "timeout", code="yookassa_unreachable"
            )

        api.create_payment.side_effect = create_payment
        with self.assertRaises(PaymentError):
            initiate_yookassa_payment(order, client=api)
        item = order.items.get()
        item.product_title = "Other"
        item.save(update_fields=["product_title"])
        with self.assertRaises(PaymentError) as ctx:
            initiate_yookassa_payment(order, client=api)
        self.assertEqual(ctx.exception.code, "receipt_snapshot_mismatch")

    @patch("apps.payments.yookassa_service.YooKassaClient")
    def test_succeeded_does_not_treat_receipt_pending_as_unpaid(self, MockClient):
        order = _order()
        api = MockClient.return_value

        def create_payment(**kwargs):
            payment = Payment.objects.get(order=order)
            return _response(order, payment)

        api.create_payment.side_effect = create_payment
        payment = initiate_yookassa_payment(order, client=api).payment

        def get_payment(yk_id):
            return _response(order, payment, status="succeeded", registration="pending")

        api.get_payment.side_effect = get_payment
        synced = sync_payment_from_yookassa(payment, client=api)
        self.assertEqual(synced.status, Payment.STATUS_PAID)
        self.assertEqual(synced.receipt_registration, "pending")
        order.refresh_from_db()
        self.assertEqual(order.payment_status, Order.PAYMENT_STATUS_PAID)

        def get_later(yk_id):
            return _response(order, payment, status="succeeded", registration="succeeded")

        api.get_payment.side_effect = get_later
        again = sync_payment_from_yookassa(Payment.objects.get(pk=payment.pk), client=api)
        self.assertEqual(again.status, Payment.STATUS_PAID)
        self.assertEqual(again.receipt_registration, "succeeded")

    @patch("apps.payments.yookassa_service.YooKassaClient")
    def test_webhook_replay_does_not_create_second_payment(self, MockClient):
        order = _order()
        api = MockClient.return_value

        def create_payment(**kwargs):
            payment = Payment.objects.get(order=order)
            return _response(order, payment)

        api.create_payment.side_effect = create_payment
        payment = initiate_yookassa_payment(order, client=api).payment
        api.get_payment.side_effect = lambda yk_id: _response(
            order, payment, status="succeeded", registration="succeeded"
        )
        payload = {
            "event": "payment.succeeded",
            "object": {"id": payment.yookassa_payment_id, "status": "succeeded"},
        }
        handle_yookassa_webhook(payload, client=api)
        handle_yookassa_webhook(payload, client=api)
        self.assertEqual(Payment.objects.filter(order=order, status=Payment.STATUS_PAID).count(), 1)
        order.refresh_from_db()
        self.assertEqual(order.payment_status, Order.PAYMENT_STATUS_PAID)

    def test_api_unavailable_does_not_mark_paid(self):
        order = _order()
        with patch("apps.payments.yookassa_service.YooKassaClient") as MockClient:
            api = MockClient.return_value
            from integrations.yookassa.client import YooKassaError

            api.create_payment.side_effect = YooKassaError("down", code="yookassa_unreachable")
            with self.assertRaises(PaymentError):
                initiate_online_payment(order)
        payment = Payment.objects.get(order=order)
        self.assertNotEqual(payment.status, Payment.STATUS_PAID)
        order.refresh_from_db()
        self.assertEqual(order.payment_status, Order.PAYMENT_STATUS_UNPAID)

    def test_vat_code_comes_from_settings(self):
        order = _order()
        with override_settings(YOOKASSA_RECEIPT_VAT_CODE="11"):
            receipt = build_payment_receipt(order, order.total_amount)
        self.assertEqual(receipt["items"][0]["vat_code"], 11)

    def test_discounted_unit_price_is_used(self):
        order = _order(items=[("Phone", 1, "800.00")], total="800.00")
        receipt = build_payment_receipt(order, order.total_amount)
        self.assertEqual(receipt["items"][0]["amount"]["value"], "800.00")

    def test_rounding_keeps_kopecks(self):
        order = _order(items=[("Phone", 3, "33.33")], total="99.99")
        receipt = build_payment_receipt(order, order.total_amount)
        total = Decimal(receipt["items"][0]["amount"]["value"]) * receipt["items"][0]["quantity"]
        self.assertEqual(total, Decimal("99.99"))

    def test_invalid_email_rejected(self):
        order = _order(email="not-an-email")
        with self.assertRaises(PaymentError) as ctx:
            build_payment_receipt(order, order.total_amount)
        self.assertEqual(ctx.exception.code, "receipt_email_required")

    def test_quantity_must_be_positive(self):
        order = _order()
        OrderItem.objects.filter(order=order).update(quantity=0, item_total=Decimal("0.00"))
        with self.assertRaises(PaymentError) as ctx:
            build_payment_receipt(order, order.total_amount)
        self.assertEqual(ctx.exception.code, "receipt_quantity_invalid")

    @patch("apps.payments.yookassa_service.YooKassaClient")
    def test_missing_tax_settings_do_not_call_yookassa(self, MockClient):
        order = _order()
        api = MockClient.return_value
        with override_settings(
            YOOKASSA_RECEIPT_VAT_CODE="",
            YOOKASSA_RECEIPT_PAYMENT_MODE="",
            YOOKASSA_RECEIPT_PAYMENT_SUBJECT="",
        ):
            with self.assertRaises(PaymentError) as ctx:
                initiate_yookassa_payment(order, client=api)
        self.assertEqual(ctx.exception.code, "receipt_tax_settings_missing")
        api.create_payment.assert_not_called()
        order.refresh_from_db()
        self.assertEqual(order.payment_status, Order.PAYMENT_STATUS_UNPAID)

    @patch("apps.orders.tasks.enqueue_order_sync")
    @patch("apps.payments.yookassa_service.YooKassaClient")
    def test_onec_not_sent_before_payment_and_once_after(self, MockClient, enqueue):
        order = _order()
        api = MockClient.return_value

        def create_payment(**kwargs):
            payment = Payment.objects.get(order=order)
            return _response(order, payment)

        api.create_payment.side_effect = create_payment
        payment = initiate_yookassa_payment(order, client=api).payment
        enqueue.assert_not_called()

        api.get_payment.side_effect = lambda yk_id: _response(
            order, payment, status="succeeded", registration="pending"
        )
        with self.captureOnCommitCallbacks(execute=True):
            sync_payment_from_yookassa(payment, client=api)
        self.assertEqual(enqueue.call_count, 1)
        self.assertTrue(enqueue.call_args.kwargs.get("paid") or enqueue.call_args.args[1:] == (True,))

        with self.captureOnCommitCallbacks(execute=True):
            sync_payment_from_yookassa(Payment.objects.get(pk=payment.pk), client=api)
        self.assertEqual(enqueue.call_count, 1)

    @patch("apps.orders.tasks.enqueue_order_sync")
    @patch("apps.payments.yookassa_service.YooKassaClient")
    def test_canceled_payment_is_not_paid_and_not_sent_to_onec(self, MockClient, enqueue):
        order = _order()
        api = MockClient.return_value

        def create_payment(**kwargs):
            payment = Payment.objects.get(order=order)
            return _response(order, payment)

        api.create_payment.side_effect = create_payment
        payment = initiate_yookassa_payment(order, client=api).payment
        api.get_payment.side_effect = lambda yk_id: _response(order, payment, status="canceled")
        synced = sync_payment_from_yookassa(payment, client=api)
        self.assertEqual(synced.status, Payment.STATUS_FAILED)
        order.refresh_from_db()
        self.assertEqual(order.payment_status, Order.PAYMENT_STATUS_UNPAID)
        enqueue.assert_not_called()

    @patch("apps.payments.yookassa_service.YooKassaClient")
    def test_second_paid_payment_is_rejected(self, MockClient):
        order = _order()
        first = Payment.objects.create(
            order=order,
            provider=Payment.PROVIDER_YOOKASSA,
            status=Payment.STATUS_PAID,
            amount=order.total_amount,
            amount_kopecks=100000,
            currency="RUB",
            merchant_order_number="paid-1",
            yookassa_payment_id="yk-paid-1",
        )
        second = Payment.objects.create(
            order=order,
            provider=Payment.PROVIDER_YOOKASSA,
            status=Payment.STATUS_PENDING,
            amount=order.total_amount,
            amount_kopecks=100000,
            currency="RUB",
            merchant_order_number="paid-2",
            yookassa_payment_id="yk-paid-2",
        )
        api = MockClient.return_value
        api.get_payment.return_value = _response(order, second, status="succeeded")
        api.get_payment.return_value["id"] = "yk-paid-2"
        synced = sync_payment_from_yookassa(second, client=api)
        self.assertEqual(synced.status, Payment.STATUS_FAILED)
        first.refresh_from_db()
        self.assertEqual(first.status, Payment.STATUS_PAID)
        self.assertEqual(Payment.objects.filter(order=order, status=Payment.STATUS_PAID).count(), 1)

    @patch("apps.orders.tasks.enqueue_order_sync")
    @patch("apps.payments.yookassa_service.YooKassaClient")
    def test_celery_reconcile_updates_receipt_without_second_onec(self, MockClient, enqueue):
        from apps.payments.services import reconcile_open_payments

        order = _order()
        payment = Payment.objects.create(
            order=order,
            provider=Payment.PROVIDER_YOOKASSA,
            status=Payment.STATUS_PAID,
            amount=order.total_amount,
            amount_kopecks=100000,
            currency="RUB",
            merchant_order_number="rcpt-paid",
            yookassa_payment_id="yk-rcpt-paid",
            receipt_registration="pending",
        )
        Order.objects.filter(pk=order.pk).update(payment_status=Order.PAYMENT_STATUS_PAID)
        api = MockClient.return_value
        api.get_payment.return_value = _response(order, payment, status="succeeded", registration="succeeded")
        api.get_payment.return_value["id"] = "yk-rcpt-paid"
        reconcile_open_payments(older_than_minutes=0, limit=20)
        reconcile_open_payments(older_than_minutes=0, limit=20)
        payment.refresh_from_db()
        self.assertEqual(payment.status, Payment.STATUS_PAID)
        self.assertEqual(payment.receipt_registration, "succeeded")
        enqueue.assert_not_called()

    @patch("apps.payments.yookassa_service.sync_refund_from_yookassa")
    def test_full_refund_webhook_does_not_send_receipt(self, sync_refund):
        order = _order()
        payment = Payment.objects.create(
            order=order,
            provider=Payment.PROVIDER_YOOKASSA,
            status=Payment.STATUS_PAID,
            amount=order.total_amount,
            amount_kopecks=100000,
            currency="RUB",
            merchant_order_number="rf-1",
            yookassa_payment_id="yk-rf-1",
            receipt_snapshot={"items": []},
        )
        sync_refund.return_value = payment
        handle_yookassa_webhook(
            {"event": "refund.succeeded", "object": {"id": "rf-1", "status": "succeeded"}},
        )
        sync_refund.assert_called_once()
        self.assertNotIn("receipt", sync_refund.call_args.kwargs)

    def test_logs_do_not_contain_secret_or_receipt_email(self):
        order = _order()
        with self.assertLogs("apps.payments.yookassa_service", level="INFO") as captured:
            with override_settings(YOOKASSA_RECEIPT_VAT_CODE=""):
                with self.assertRaises(PaymentError):
                    initiate_yookassa_payment(order, client=object())
        joined = "\n".join(captured.output)
        self.assertNotIn("test_secret_key_value", joined)
        self.assertNotIn("buyer@example.com", joined)

    def test_online_order_without_email_is_rejected(self):
        from apps.orders.serializers import OrderCreateSerializer

        order = _order()
        product = order.items.get().product
        ser = OrderCreateSerializer(
            data={
                "full_name": "Иван",
                "phone": "79001112233",
                "delivery_type": Order.DELIVERY_PICKUP,
                "store": str(order.store_id),
                "payment_type": Order.PAYMENT_ONLINE,
                "items": [{"product_id": str(product.id), "quantity": 1}],
                "total_amount": "1000.00",
                "consent_personal_data": True,
                "consent_offer": True,
            }
        )
        self.assertFalse(ser.is_valid())
        self.assertIn("email", ser.errors)
