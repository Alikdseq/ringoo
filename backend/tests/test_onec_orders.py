"""Мок-тесты SiteOrders, резерва серий, guest reg, URL, stub retries."""

from __future__ import annotations

import json
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.test import TestCase, TransactionTestCase, override_settings

from apps.orders.models import Order, OrderItem
from apps.orders.services import cancel_order_and_release_stock
from apps.orders.tasks import sync_order_to_onec_task
from apps.products.models import Category, Product
from apps.stores.models import Stock, Store
from apps.users.models import UserProfile
from integrations.onec.client import OneCClient, OneCClientError
from integrations.onec.importer import diagnose_stale_blank_series_stocks
from integrations.onec.orders import (
    plan_and_reserve_at_store,
    resolve_warehouse_id,
    sync_order_to_onec,
)
from integrations.onec.registration import register_user_in_onec
from integrations.onec.url_utils import OneCBaseUrlError, normalize_onec_base_url

User = get_user_model()

WH_A = "22222222-2222-4222-8222-222222222222"
CLIENT_ID = "44444444-4444-4444-8444-444444444444"
SERIES_A = "33333333-3333-4333-8333-333333333333"
SERIES_B = "55555555-5555-4555-8555-555555555555"
DOC_ORDER = "66666666-6666-4666-8666-666666666666"
DOC_SALE = "77777777-7777-4777-8777-777777777777"


class _FakeHTTPResponse:
    def __init__(self, body: bytes, status: int = 200, content_type: str = "application/json"):
        self._body = body
        self.status = status
        self.headers = {"Content-Type": content_type}

    def read(self, n: int = -1):
        if n is None or n < 0:
            return self._body
        return self._body[:n]

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


@override_settings(
    ONE_C_API_ENABLED=True,
    ONE_C_ORDER_SYNC_ENABLED=True,
    ONE_C_API_BASE_URL="https://example.test/razrab/hs",
)
class OneCOrdersSyncTests(TestCase):
    def setUp(self):
        self.category = Category.objects.create(title="Phones", slug="phones")
        self.store = Store.objects.create(
            name="Магазин А",
            slug="store-a",
            address="ул. Тест",
            city="Город",
            onec_warehouse_id=WH_A,
        )
        self.product = Product.objects.create(
            title="iPhone Test",
            slug="iphone-test",
            sku="SKU-1",
            category=self.category,
            price=Decimal("5500.00"),
            onec_code="00-00034618",
            is_active=True,
        )
        Stock.objects.create(
            product=self.product,
            store=self.store,
            quantity=5,
            onec_series_id="",
        )

    def _order(self, *, user=None, **kwargs):
        order = Order.objects.create(
            user=user,
            full_name=kwargs.get("full_name", "Иванов Иван Иванович"),
            phone=kwargs.get("phone", "+79991234567"),
            delivery_type=Order.DELIVERY_PICKUP,
            store=self.store,
            payment_type=kwargs.get("payment_type", Order.PAYMENT_CASH),
            payment_status=kwargs.get("payment_status", Order.PAYMENT_STATUS_UNPAID),
            total_amount=Decimal("5500.00"),
            status=Order.STATUS_NEW,
        )
        OrderItem.objects.create(
            order=order,
            product=self.product,
            product_title=self.product.title,
            product_sku=self.product.sku,
            quantity=1,
            price=Decimal("5500.00"),
            item_total=Decimal("5500.00"),
            onec_product_code="00-00034618",
            onec_series_id=kwargs.get("series_id", ""),
            source_store=self.store,
        )
        return order

    def _client(self):
        return OneCClient(
            enabled=True,
            base_url="https://example.test/razrab/hs",
            username="u",
            password="p",
        )

    def test_endpoints_and_warehouse_from_store(self):
        c = self._client()
        self.assertTrue(c.build_url(c.endpoints.orders).endswith("SiteOrders/orders"))
        self.assertIn("/razrab/hs/", c.base_url)
        order = self._order()
        self.assertEqual(resolve_warehouse_id(order), WH_A)
        delivery = self._order()
        delivery.delivery_type = Order.DELIVERY_DELIVERY
        delivery.save()
        self.assertEqual(resolve_warehouse_id(delivery), WH_A)

    def test_register_parses_partner_id(self):
        """Инструкция: ответ регистрации — {"partnerId", "created"}; сохраняется partnerId (UUID)."""
        user = User.objects.create_user(phone="79001110001", password="pass12345")
        UserProfile.objects.create(user=user, first_name="Иван", last_name="Иванов")
        body = json.dumps({"partnerId": CLIENT_ID, "created": True}).encode()
        with patch.object(
            OneCClient,
            "_http_open",
            return_value=_FakeHTTPResponse(body, status=201),
        ):
            result = register_user_in_onec(user, client=self._client())
        user.refresh_from_db()
        self.assertEqual(result.partner_id, CLIENT_ID)

    def test_guest_timeout_rechecked_by_identical_registration_replay(self):
        """
        Этап 2: тайм-аут регистрации гостя больше не уводит заказ в ручную сверку.
        registrate — «найти или создать» по ФИО и телефону, поэтому результат проверяется
        повтором ИДЕНТИЧНОГО запроса по расписанию (не сразу, не слепо). Заказ в 1С не
        отправляется, пока partnerId неизвестен.
        """
        from apps.orders.models import OneCOperation
        from integrations.onec.orders import OneCOrderSyncError

        order = self._order()
        api = MagicMock()
        api.register_partner.side_effect = OneCClientError("timeout", status_code=None)
        with self.assertRaises(OneCOrderSyncError) as ctx:
            sync_order_to_onec(order.pk, paid=False, client=api)
        self.assertTrue(ctx.exception.retryable)
        order.refresh_from_db()
        self.assertEqual(order.onec_sync_status, Order.ONEC_SYNC_PENDING)
        api.create_or_update_order.assert_not_called()
        reg = OneCOperation.objects.get(kind=OneCOperation.KIND_REGISTER_PARTNER, order=order)
        self.assertEqual(reg.status, OneCOperation.STATUS_UNCERTAIN)
        self.assertTrue(reg.ambiguous)
        self.assertIsNotNone(reg.next_attempt_at)

        # До срока проверки повтор не отправляется (нет «шторма» повторов).
        api2 = MagicMock()
        again = sync_order_to_onec(order.pk, paid=False, client=api2)
        self.assertTrue(again.get("skipped"))
        api2.register_partner.assert_not_called()

        # Срок наступил: тот же запрос → 1С находит контрагента (200, created=false) → заказ уходит.
        OneCOperation.objects.filter(order=order).update(next_attempt_at=None)
        api3 = MagicMock()
        api3.register_partner.return_value = {"partnerId": CLIENT_ID, "created": False, "http_status": 200}
        api3.create_or_update_order.return_value = {
            "orderId": str(order.pk),
            "documentId": DOC_ORDER,
            "documentNumber": "N-1",
            "documentType": "ЗаказКлиента",
            "created": True,
            "posted": False,
            "http_status": 201,
        }
        done = sync_order_to_onec(order.pk, paid=False, client=api3)
        self.assertTrue(done["ok"])
        self.assertEqual(api.register_partner.call_args, api3.register_partner.call_args)
        api3.create_or_update_order.assert_called_once()
        order.refresh_from_db()
        self.assertEqual(order.onec_client_id, CLIENT_ID)
        self.assertEqual(order.onec_sync_status, Order.ONEC_SYNC_SYNCED)

    def test_guest_http_500_limited_retry_without_order_send(self):
        """
        Инструкция (таблица ошибок): 500 — повтор с задержкой.
        Ранее 500 при регистрации гостя переводил заказ в pending_review; теперь
        заказ ждёт повтора по расписанию журнала, заказ в 1С не отправляется.
        """
        from apps.orders.models import OneCOperation
        from integrations.onec.orders import OneCOrderSyncError

        order = self._order()
        api = MagicMock()
        api.register_partner.side_effect = OneCClientError("500", status_code=500)
        with self.assertRaises(OneCOrderSyncError) as ctx:
            sync_order_to_onec(order.pk, paid=False, client=api)
        self.assertTrue(ctx.exception.retryable)
        order.refresh_from_db()
        self.assertEqual(order.onec_sync_status, Order.ONEC_SYNC_PENDING)
        self.assertEqual(order.onec_sync_claim, "")
        api.create_or_update_order.assert_not_called()
        create_op = OneCOperation.objects.get(kind=OneCOperation.KIND_CREATE_ORDER, order=order)
        self.assertEqual(create_op.status, OneCOperation.STATUS_RETRY)
        self.assertEqual(create_op.attempts, 0)
        self.assertEqual(create_op.last_error_code, "waiting_registration")

    def _user_with_partner(self, phone):
        user = User.objects.create_user(phone=phone, password="pass12345")
        user.onec_partner_id = CLIENT_ID
        user.save(update_fields=["onec_partner_id"])
        return user

    def test_online_order_sent_once_after_payment(self):
        """
        Инструкция: online-заказ отправляется только после подтверждённой оплаты
        и один раз с paid=true (ранее: сначала paid=false, затем paid=true).
        """
        order = self._order(payment_type=Order.PAYMENT_ONLINE)
        order.user = self._user_with_partner("79001110002")
        order.save(update_fields=["user"])

        api = MagicMock()
        early = sync_order_to_onec(order.pk, paid=False, client=api)
        self.assertEqual(early["reason"], "online_awaiting_payment")
        not_confirmed = sync_order_to_onec(order.pk, paid=True, client=api)
        self.assertEqual(not_confirmed["reason"], "online_payment_not_confirmed")
        api.create_or_update_order.assert_not_called()

        Order.objects.filter(pk=order.pk).update(payment_status=Order.PAYMENT_STATUS_PAID)
        api.create_or_update_order.side_effect = lambda payload: {
            "orderId": payload["orderId"],
            "documentType": "РеализацияТоваровУслуг",
            "documentId": DOC_SALE,
            "documentNumber": "0000-000124",
            "created": True,
            "posted": True,
            "http_status": 201,
        }
        result = sync_order_to_onec(order.pk, paid=True, client=api)
        self.assertTrue(result["ok"])
        sent = api.create_or_update_order.call_args[0][0]
        self.assertIs(sent["paid"], True)
        self.assertEqual(sent["warehouseId"], WH_A)
        again = sync_order_to_onec(order.pk, paid=True, client=api)
        self.assertEqual(again["reason"], "already_synced")
        self.assertEqual(api.create_or_update_order.call_count, 1)
        order.refresh_from_db()
        self.assertEqual(order.onec_sync_status, Order.ONEC_SYNC_PAID)
        self.assertTrue(order.onec_paid)

    def test_in_store_order_not_resent_after_till_payment(self):
        """Инструкция: оплата в магазине — paid=false при оформлении; после кассы повторно не отправлять."""
        order = self._order()
        order.user = self._user_with_partner("79001110003")
        order.save(update_fields=["user"])
        api = MagicMock()
        api.create_or_update_order.side_effect = lambda payload: {
            "orderId": payload["orderId"],
            "documentType": "ЗаказКлиента",
            "documentId": DOC_ORDER,
            "documentNumber": "0000-000123",
            "created": True,
            "posted": False,
            "http_status": 201,
        }
        self.assertTrue(sync_order_to_onec(order.pk, paid=False, client=api)["ok"])
        Order.objects.filter(pk=order.pk).update(payment_status=Order.PAYMENT_STATUS_PAID)
        again = sync_order_to_onec(order.pk, paid=True, client=api)
        self.assertTrue(again.get("skipped"))
        self.assertEqual(api.create_or_update_order.call_count, 1)
        order.refresh_from_db()
        self.assertEqual(order.onec_sync_status, Order.ONEC_SYNC_SYNCED)
        self.assertFalse(order.onec_paid)
        self.assertFalse(order.onec_posted)

    def test_missing_document_id_not_synced(self):
        order = self._order()
        user = User.objects.create_user(phone="79001110009", password="x")
        user.onec_partner_id = CLIENT_ID
        user.save()
        order.user = user
        order.save()
        api = MagicMock()
        api.create_or_update_order.return_value = {
            "orderId": str(order.pk),
            "created": True,
            "posted": False,
            "http_status": 201,
        }
        result = sync_order_to_onec(order.pk, paid=False, client=api)
        self.assertFalse(result.get("ok"))
        order.refresh_from_db()
        self.assertEqual(order.onec_sync_status, Order.ONEC_SYNC_PENDING_REVIEW)
        self.assertFalse(order.onec_document_id)

    def test_bad_base_url_blocks_without_network(self):
        order = self._order()
        user = User.objects.create_user(phone="79001110010", password="x")
        user.onec_partner_id = CLIENT_ID
        user.save()
        order.user = user
        order.save()
        api = MagicMock()
        with override_settings(ONE_C_API_BASE_URL="http://example.test/ut11_test/hs"):
            result = sync_order_to_onec(order.pk, paid=False, client=api)
        self.assertTrue(result.get("blocked") or not result.get("ok"))
        api.create_or_update_order.assert_not_called()
        api.register_partner.assert_not_called()

    def test_cancel_releases_store_reservation(self):
        order = self._order()
        Stock.objects.filter(product=self.product, store=self.store).update(quantity=5, reserved_quantity=1)
        cancel_order_and_release_stock(order, reason="test")
        row = Stock.objects.get(product=self.product, store=self.store, onec_series_id="")
        self.assertEqual(row.reserved_quantity, 0)

    @override_settings(
        ONE_C_SYNC_PARTNER_ON_REGISTER=False,
        ONE_C_ORDER_SYNC_ENABLED=True,
    )
    def test_user_order_registers_partner_before_sending_order(self):
        from apps.orders.models import OneCOperation

        user = User.objects.create_user(
            phone="79001110020",
            password="pass12345",
            first_name="Иван",
            last_name="Иванов",
        )
        UserProfile.objects.create(
            user=user,
            first_name="Иван",
            last_name="Иванов",
        )
        order = self._order(user=user)
        api = MagicMock()
        api.register_partner.return_value = {
            "partnerId": CLIENT_ID,
            "created": True,
            "http_status": 201,
        }
        api.create_or_update_order.side_effect = lambda payload: {
            "orderId": payload["orderId"],
            "documentId": DOC_ORDER,
            "documentNumber": "TEST-001",
            "documentType": "ЗаказКлиента",
            "created": True,
            "posted": False,
            "http_status": 201,
        }
        result = sync_order_to_onec(order.pk, paid=False, client=api)
        self.assertTrue(result["ok"])
        api.register_partner.assert_called_once()
        api.create_or_update_order.assert_called_once()
        sent_payload = api.create_or_update_order.call_args.args[0]
        self.assertEqual(sent_payload["ClientId"], CLIENT_ID)
        user.refresh_from_db()
        order.refresh_from_db()
        self.assertEqual(user.onec_partner_id, CLIENT_ID)
        self.assertEqual(order.onec_client_id, CLIENT_ID)
        self.assertEqual(order.onec_sync_status, Order.ONEC_SYNC_SYNCED)
        registration = OneCOperation.objects.get(
            kind=OneCOperation.KIND_REGISTER_PARTNER,
            user=user,
        )
        self.assertEqual(registration.status, OneCOperation.STATUS_SUCCEEDED)


class OneCUrlUtilsTests(TestCase):
    def test_normalize_slash_variants(self):
        a = normalize_onec_base_url("http://example.test/razrab/hs")
        b = normalize_onec_base_url("http://example.test/razrab/hs/")
        self.assertEqual(a, b)
        self.assertTrue(a.endswith("/razrab/hs/"))

    def test_reject_ut11_and_double_path(self):
        with self.assertRaises(OneCBaseUrlError):
            normalize_onec_base_url("http://example.test/ut11_test/hs")
        with self.assertRaises(OneCBaseUrlError):
            normalize_onec_base_url("http://example.test/razrab/hs/razrab/hs")


class OneCSeriesReserveTests(TransactionTestCase):
    def setUp(self):
        self.category = Category.objects.create(title="Phones", slug="phones-s")
        self.store = Store.objects.create(name="A", slug="store-ser", address="a", city="c", onec_warehouse_id=WH_A)
        self.product = Product.objects.create(
            title="Serial",
            slug="serial-phone",
            sku="SER-1",
            category=self.category,
            price=Decimal("1000.00"),
            onec_code="00-00000001",
            is_active=True,
        )
        Stock.objects.create(
            product=self.product,
            store=self.store,
            quantity=1,
            onec_series_id=SERIES_A,
        )

    def test_second_reserve_same_series_fails(self):
        lines1 = plan_and_reserve_at_store(
            product=self.product,
            quantity=1,
            price=Decimal("1000.00"),
            store_id=self.store.pk,
        )
        self.assertEqual(lines1[0]["onec_series_id"], SERIES_A)
        from integrations.onec.orders import InsufficientStockAtStore

        with self.assertRaises(InsufficientStockAtStore):
            plan_and_reserve_at_store(
                product=self.product,
                quantity=1,
                price=Decimal("1000.00"),
                store_id=self.store.pk,
            )
        row = Stock.objects.get(onec_series_id=SERIES_A)
        self.assertEqual(row.reserved_quantity, 1)

    def test_does_not_take_series_from_other_store(self):
        other = Store.objects.create(name="B", slug="store-ser-b", address="b", city="c", onec_warehouse_id="x")
        Stock.objects.create(
            product=self.product,
            store=other,
            quantity=1,
            onec_series_id=SERIES_B,
        )
        from integrations.onec.orders import InsufficientStockAtStore

        Stock.objects.filter(onec_series_id=SERIES_A).update(quantity=0)
        with self.assertRaises(InsufficientStockAtStore):
            plan_and_reserve_at_store(
                product=self.product,
                quantity=1,
                price=Decimal("1000.00"),
                store_id=self.store.pk,
            )


class OneCStubRetryTests(TestCase):
    def test_stub_does_not_recurse_on_retryable(self):
        from config.optional_task import is_celery_available

        if is_celery_available():
            self.skipTest("Real Celery installed — stub recursion N/A")

        with patch(
            "integrations.onec.orders.sync_order_to_onec",
            side_effect=__import__("integrations.onec.orders", fromlist=["OneCOrderSyncError"]).OneCOrderSyncError(
                "tmp", retryable=True, status_code=500
            ),
        ):
            # Nested delay must not explode: task catches and returns without re-delay in stub
            result = sync_order_to_onec_task.delay("00000000-0000-0000-0000-000000000001")
        self.assertFalse(result.get("ok"))


class OneCStockDiagnoseTests(TestCase):
    def test_diagnose_blank_series_when_serial_exists(self):
        cat = Category.objects.create(title="C", slug="c-diag")
        store = Store.objects.create(name="S", slug="s-diag", address="a", city="c")
        product = Product.objects.create(title="P", slug="p-diag", category=cat, price=Decimal("1"), is_active=True)
        Stock.objects.create(product=product, store=store, quantity=2, onec_series_id="")
        Stock.objects.create(product=product, store=store, quantity=1, onec_series_id=SERIES_A)
        report = diagnose_stale_blank_series_stocks()
        self.assertGreaterEqual(report["suspect_count"], 1)
        self.assertEqual(report["action"], "report_only")
