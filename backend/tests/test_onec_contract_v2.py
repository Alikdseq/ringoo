"""
Интеграция Ringoo ↔ 1С по инструкции Ringoo_1C_API_v2: HTTP-клиент, регистрация,
создание, повторы, отмена, сверка. Только фейковые клиенты — без сети.
"""

from __future__ import annotations

import io
import json
import urllib.error
from datetime import timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.orders.models import OneCOperation, Order, OrderItem
from apps.products.models import Category, Product
from apps.stores.models import Store
from apps.users.models import UserProfile
from integrations.onec.client import OneCClient, OneCClientError
from integrations.onec.orders import (
    OneCOrderSyncError,
    cancel_order_in_onec,
    classify_onec_error,
    reconcile_onec_orders,
    sync_order_to_onec,
)
from integrations.onec.registration import (
    OneCRegistrationError,
    normalize_phone_for_onec,
    register_user_in_onec,
    split_full_name_strict,
)

User = get_user_model()

WH = "11111111-1111-4111-8111-111111111111"
CLIENT_ID = "44444444-4444-4444-8444-444444444444"
DOC_ORDER = "66666666-6666-4666-8666-666666666666"
DOC_SALE = "77777777-7777-4777-8777-777777777777"
OTHER_DOC = "88888888-8888-4888-8888-888888888888"
BASE = "https://example.test/razrab/hs"

ONEC_SETTINGS = dict(
    ONE_C_API_ENABLED=True,
    ONE_C_ORDER_SYNC_ENABLED=True,
    ONE_C_API_BASE_URL=BASE,
    ONE_C_ORDER_SYNC_MAX_ATTEMPTS=5,
    ONE_C_SYNC_CLAIM_STALE_SECONDS=900,
)


class _Resp:
    def __init__(self, body: bytes, status: int = 200, content_type: str = "application/json; charset=utf-8"):
        self._body = body
        self.status = status
        self.headers = {"Content-Type": content_type} if content_type else {}

    def read(self, n: int = -1):
        return self._body if n is None or n < 0 else self._body[:n]

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def _client(base=BASE):
    return OneCClient(enabled=True, base_url=base, username="site_user", password="s3cr3t", timeout=5)


def _http_error(code, body=b"", content_type="application/json"):
    hdrs = {"Content-Type": content_type}
    return urllib.error.HTTPError(f"{BASE}/x", code, "err", hdrs=hdrs, fp=io.BytesIO(body))


@override_settings(**ONEC_SETTINGS)
class OneCHttpContractTests(TestCase):
    def test_registration_request_shape_and_headers(self):
        captured = {}

        def fake_open(req):
            captured["method"] = req.get_method()
            captured["url"] = req.full_url
            captured["headers"] = {k.lower(): v for k, v in req.header_items()}
            captured["body"] = json.loads(req.data.decode("utf-8"))
            return _Resp(json.dumps({"partnerId": CLIENT_ID, "created": True}).encode(), status=201)

        with patch.object(OneCClient, "_http_open", side_effect=fake_open):
            data = _client().register_partner(last_name="Иванов", first_name="Иван", phone="79001112233")
        self.assertEqual(data, {"partnerId": CLIENT_ID, "created": True, "http_status": 201})
        self.assertEqual(captured["method"], "POST")
        self.assertTrue(captured["url"].endswith("/SiteRegistration/registrate"))
        self.assertEqual(captured["body"], {"lastName": "Иванов", "firstName": "Иван", "phone": "79001112233"})
        self.assertNotIn("middleName", captured["body"])
        self.assertEqual(captured["headers"]["content-type"], "application/json; charset=utf-8")
        self.assertEqual(captured["headers"]["accept"], "application/json")
        self.assertTrue(captured["headers"]["authorization"].startswith("Basic "))

    def test_http_scheme_rejected_without_network(self):
        with patch.object(OneCClient, "_http_open") as opener:
            with self.assertRaises(OneCClientError):
                _client("http://example.test/razrab/hs").create_or_update_order({"orderId": "x"})
        opener.assert_not_called()

    def test_non_json_or_empty_or_broken_200_rejected(self):
        cases = [
            (b"<html>ok</html>", "text/html"),
            (b"", "application/json"),
            (b"{not json", "application/json"),
            (b"[1, 2]", "application/json"),
            (b'{"orderId": "x"}', ""),
        ]
        for body, ctype in cases:
            with self.subTest(ctype=ctype, body=body):
                with patch.object(OneCClient, "_http_open", return_value=_Resp(body, content_type=ctype)):
                    with self.assertRaises(OneCClientError) as ctx:
                        _client().create_or_update_order({"orderId": "x"})
                self.assertEqual(classify_onec_error(ctx.exception), ("bad_response", False))

    def test_error_body_parsed_only_for_json(self):
        err = _http_error(422, json.dumps({"error": "Серия не найдена"}).encode())
        with patch.object(OneCClient, "_http_open", side_effect=err):
            with self.assertRaises(OneCClientError) as ctx:
                _client().create_or_update_order({"orderId": "x"})
        self.assertEqual(ctx.exception.status_code, 422)
        self.assertEqual(ctx.exception.onec_error, "Серия не найдена")

        html = _http_error(401, b"<html>Unauthorized</html>", "text/html")
        with patch.object(OneCClient, "_http_open", side_effect=html):
            with self.assertRaises(OneCClientError) as ctx:
                _client().create_or_update_order({"orderId": "x"})
        self.assertEqual(ctx.exception.status_code, 401)
        self.assertEqual(ctx.exception.onec_error, "")

    def test_error_key_in_200_is_error(self):
        body = json.dumps({"error": "x"}).encode()
        with patch.object(OneCClient, "_http_open", return_value=_Resp(body)):
            with self.assertRaises(OneCClientError):
                _client().create_or_update_order({"orderId": "x"})

    def test_registration_requires_uuid_partner_id(self):
        body = json.dumps({"partnerId": "123", "created": True}).encode()
        with patch.object(OneCClient, "_http_open", return_value=_Resp(body, status=201)):
            with self.assertRaises(OneCClientError):
                _client().register_partner(last_name="А", first_name="Б", phone="79001112233")

    def test_cancel_requires_bool_paid(self):
        with self.assertRaises(OneCClientError):
            _client().cancel_order(order_id="x", paid="false")

    def test_classification_table(self):
        expected = {
            None: ("timeout_or_network", True),
            400: ("http_400", False),
            401: ("http_401", False),
            403: ("http_403", False),
            404: ("http_404", False),
            409: ("http_409", False),
            422: ("http_422", False),
            500: ("http_500", True),
            502: ("http_502", True),
            503: ("http_503", True),
            504: ("http_504", True),
        }
        for status, result in expected.items():
            self.assertEqual(classify_onec_error(OneCClientError("x", status_code=status)), result)


@override_settings(
    CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": "onec-v2-reg"}},
    **ONEC_SETTINGS,
)
class OneCRegistrationContractTests(TestCase):
    def setUp(self):
        cache.clear()

    def _user(self, phone="79001112233"):
        user = User.objects.create_user(phone=phone, password="pass12345")
        UserProfile.objects.create(user=user, first_name="Иван", last_name="Иванов")
        return user

    def test_phone_normalization_rules(self):
        self.assertEqual(normalize_phone_for_onec("8 (900) 111-22-33"), "79001112233")
        self.assertEqual(normalize_phone_for_onec("+7 900 111 22 33"), "79001112233")
        self.assertEqual(normalize_phone_for_onec("9001112233"), "79001112233")
        self.assertIsNone(normalize_phone_for_onec("12345"))
        self.assertIsNone(normalize_phone_for_onec("19001112233"))

    def test_one_word_name_not_split(self):
        self.assertEqual(split_full_name_strict("Иван"), ("", "", ""))
        self.assertEqual(split_full_name_strict("Иванов  Иван Иванович"), ("Иванов", "Иван", "Иванович"))

    def test_5xx_retryable_without_partner(self):
        user = self._user()
        api = MagicMock()
        api.register_partner.side_effect = OneCClientError("x", status_code=503)
        # 5xx: 1С могла успеть создать партнёра — результат неизвестен, проверка повтором того же запроса.
        result = register_user_in_onec(user, client=api)
        self.assertIsNone(result.partner_id)
        self.assertFalse(result.skipped)
        user.refresh_from_db()
        self.assertFalse(user.onec_partner_id)
        self.assertNotEqual(user.onec_partner_status, User.ONEC_PARTNER_PENDING_REVIEW)
        op = OneCOperation.objects.get(user=user)
        self.assertEqual(op.status, OneCOperation.STATUS_UNCERTAIN)
        self.assertTrue(op.ambiguous)
        self.assertIsNotNone(op.next_attempt_at)

    def test_429_retryable_error(self):
        user = self._user()
        api = MagicMock()
        api.register_partner.side_effect = OneCClientError("x", status_code=429)
        with self.assertRaises(OneCRegistrationError) as ctx:
            register_user_in_onec(user, client=api)
        self.assertTrue(ctx.exception.retryable)
        op = OneCOperation.objects.get(user=user)
        self.assertEqual(op.status, OneCOperation.STATUS_RETRY)

    def test_4xx_not_retryable(self):
        user = self._user()
        api = MagicMock()
        api.register_partner.side_effect = OneCClientError("x", status_code=400)
        with self.assertRaises(OneCRegistrationError) as ctx:
            register_user_in_onec(user, client=api)
        self.assertFalse(ctx.exception.retryable)

    def test_parallel_registration_skipped(self):
        """Параллельная попытка: аренда операции в БД (переживает рестарт Redis)."""
        user = self._user()
        OneCOperation.objects.create(
            kind=OneCOperation.KIND_REGISTER_PARTNER,
            business_key=f"register_partner:user:{user.pk}",
            user=user,
            params={"subject": "user"},
            status=OneCOperation.STATUS_IN_PROGRESS,
            lease_token="other-worker",
            lease_until=timezone.now() + timedelta(minutes=10),
        )
        api = MagicMock()
        result = register_user_in_onec(user, client=api)
        self.assertTrue(result.skipped)
        api.register_partner.assert_not_called()

    def test_saved_partner_id_never_reregistered_even_with_force(self):
        user = self._user()
        user.onec_partner_id = CLIENT_ID
        user.save(update_fields=["onec_partner_id"])
        api = MagicMock()
        result = register_user_in_onec(user, client=api, force=True)
        self.assertTrue(result.skipped)
        api.register_partner.assert_not_called()

    def test_partner_of_another_user_goes_to_review(self):
        other = self._user(phone="79001112244")
        other.onec_partner_id = CLIENT_ID
        other.save(update_fields=["onec_partner_id"])
        user = self._user()
        api = MagicMock()
        api.register_partner.return_value = {"partnerId": CLIENT_ID, "created": False, "http_status": 200}
        with self.assertRaises(OneCRegistrationError):
            register_user_in_onec(user, client=api)
        user.refresh_from_db()
        self.assertFalse(user.onec_partner_id)
        self.assertEqual(user.onec_partner_status, User.ONEC_PARTNER_PENDING_REVIEW)

    def test_middle_name_sent_only_when_present(self):
        user = self._user()
        user.profile.middle_name = "Петрович"
        user.profile.save()
        api = MagicMock()
        api.register_partner.return_value = {"partnerId": CLIENT_ID, "created": True, "http_status": 201}
        register_user_in_onec(user, client=api)
        kwargs = api.register_partner.call_args.kwargs
        self.assertEqual(kwargs["middle_name"], "Петрович")
        self.assertEqual(kwargs["phone"], "79001112233")


class _OrderFixture:
    def _setup_catalog(self):
        cache.clear()
        cat = Category.objects.create(title="C", slug="v2-c")
        self.store = Store.objects.create(name="S", slug="v2-s", address="a", city="c", onec_warehouse_id=WH)
        self.product = Product.objects.create(
            title="P", slug="v2-p", category=cat, price=Decimal("1000.00"), onec_code="00-00000031", is_active=True
        )
        self.user = User.objects.create_user(phone="79005550011", password="x")
        self.user.onec_partner_id = CLIENT_ID
        self.user.save(update_fields=["onec_partner_id"])

    def _order(self, *, payment_type=Order.PAYMENT_CASH, payment_status=Order.PAYMENT_STATUS_UNPAID, user=True):
        order = Order.objects.create(
            user=self.user if user else None,
            full_name="Петров Пётр",
            phone="+79005550011",
            delivery_type=Order.DELIVERY_PICKUP,
            store=self.store,
            payment_type=payment_type,
            payment_status=payment_status,
            total_amount=Decimal("2000.00"),
            status=Order.STATUS_NEW,
        )
        OrderItem.objects.create(
            order=order,
            product=self.product,
            product_title="P",
            quantity=2,
            price=Decimal("1000.00"),
            item_total=Decimal("2000.00"),
            onec_product_code="00-00000031",
            source_store=self.store,
        )
        return order

    @staticmethod
    def _ok(payload, *, doc=DOC_ORDER, created=True, posted=False, **overrides):
        data = {
            "orderId": payload["orderId"],
            "documentType": "РеализацияТоваровУслуг" if payload["paid"] else "ЗаказКлиента",
            "documentId": doc,
            "documentNumber": "0000-000001",
            "created": created,
            "posted": posted,
            "http_status": 201 if created else 200,
        }
        data.update(overrides)
        return data

    @staticmethod
    def _cancel(order):
        Order.objects.filter(pk=order.pk).update(status=Order.STATUS_CLOSED, closure_result=Order.CLOSURE_CANCELLED)


@override_settings(**ONEC_SETTINGS)
class OneCOrderCreateContractTests(_OrderFixture, TestCase):
    def setUp(self):
        self._setup_catalog()

    def test_posted_false_and_created_false_are_success(self):
        order = self._order()
        api = MagicMock()
        api.create_or_update_order.side_effect = lambda p: self._ok(p, created=False, posted=False)
        result = sync_order_to_onec(order.pk, paid=False, client=api)
        self.assertTrue(result["ok"])
        order.refresh_from_db()
        self.assertEqual(order.onec_sync_status, Order.ONEC_SYNC_SYNCED)
        self.assertEqual(order.onec_document_id, DOC_ORDER)
        self.assertFalse(order.onec_posted)
        self.assertFalse(order.onec_paid)
        self.assertEqual(order.onec_sync_claim, "")

    def test_snapshot_is_exact_sent_json(self):
        order = self._order()
        api = MagicMock()
        api.create_or_update_order.side_effect = lambda p: self._ok(p)
        sync_order_to_onec(order.pk, paid=False, client=api)
        order.refresh_from_db()
        self.assertEqual(order.onec_payload_snapshot, api.create_or_update_order.call_args[0][0])
        self.assertIs(order.onec_payload_snapshot["paid"], False)

    def test_response_mismatches_go_to_review_without_overwrite(self):
        cases = {
            "order_id_mismatch": {"orderId": "other"},
            "document_type_mismatch": {"documentType": "РеализацияТоваровУслуг"},
            "bad_document_id": {"documentId": None},
            "bad_response": {"posted": "false"},
        }
        for code, override in cases.items():
            with self.subTest(code=code):
                order = self._order()
                api = MagicMock()
                api.create_or_update_order.side_effect = lambda p, o=override: self._ok(p, **o)
                result = sync_order_to_onec(order.pk, paid=False, client=api)
                self.assertFalse(result["ok"])
                self.assertTrue(result["pending_review"])
                order.refresh_from_db()
                self.assertEqual(order.onec_sync_status, Order.ONEC_SYNC_PENDING_REVIEW)
                self.assertTrue(order.onec_last_error.startswith(code), order.onec_last_error)
                self.assertFalse(order.onec_document_id)
                self.assertEqual(order.onec_sync_claim, "")

    def test_http_errors_follow_instruction_table(self):
        """
        Этап 2: 401/403/404 (HTML/пусто — адрес публикации, авторизация) — ошибка конфигурации:
        операция ждёт исправления и продолжается сама (длинная задержка), а не «error навсегда».
        409 — стоп и сверка; 400/422 — отказ 1С по данным.
        """
        table = {
            400: (Order.ONEC_SYNC_ERROR, False, OneCOperation.STATUS_REJECTED),
            401: (Order.ONEC_SYNC_PENDING, True, OneCOperation.STATUS_RETRY),
            403: (Order.ONEC_SYNC_PENDING, True, OneCOperation.STATUS_RETRY),
            404: (Order.ONEC_SYNC_PENDING, True, OneCOperation.STATUS_RETRY),
            409: (Order.ONEC_SYNC_PENDING_REVIEW, False, OneCOperation.STATUS_ATTENTION),
            422: (Order.ONEC_SYNC_ERROR, False, OneCOperation.STATUS_REJECTED),
            500: (Order.ONEC_SYNC_PENDING, True, OneCOperation.STATUS_UNCERTAIN),
            502: (Order.ONEC_SYNC_PENDING, True, OneCOperation.STATUS_UNCERTAIN),
            503: (Order.ONEC_SYNC_PENDING, True, OneCOperation.STATUS_UNCERTAIN),
            504: (Order.ONEC_SYNC_PENDING, True, OneCOperation.STATUS_UNCERTAIN),
            None: (Order.ONEC_SYNC_PENDING, True, OneCOperation.STATUS_UNCERTAIN),
        }
        for status, (expected_status, retryable, op_status) in table.items():
            with self.subTest(status=status):
                order = self._order()
                api = MagicMock()
                api.create_or_update_order.side_effect = OneCClientError("x", status_code=status)
                with self.assertRaises(OneCOrderSyncError) as ctx:
                    sync_order_to_onec(order.pk, paid=False, client=api)
                self.assertEqual(ctx.exception.retryable, retryable)
                order.refresh_from_db()
                # Статус сохраняется, несмотря на исключение (не откатывается транзакцией).
                self.assertEqual(order.onec_sync_status, expected_status)
                self.assertFalse(order.onec_document_id)
                op = OneCOperation.objects.get(order=order, kind=OneCOperation.KIND_CREATE_ORDER)
                self.assertEqual(op.status, op_status)
                self.assertEqual(op.last_http_status, status)
                self.assertEqual(op.lease_token, "")
                self.assertEqual(op.next_attempt_at is not None, retryable)

    def test_404_json_from_onec_needs_attention(self):
        order = self._order()
        api = MagicMock()
        err = OneCClientError("x", status_code=404)
        err.onec_error = "Заказ не найден"
        api.create_or_update_order.side_effect = err
        with self.assertRaises(OneCOrderSyncError) as ctx:
            sync_order_to_onec(order.pk, paid=False, client=api)
        self.assertFalse(ctx.exception.retryable)
        op = OneCOperation.objects.get(order=order, kind=OneCOperation.KIND_CREATE_ORDER)
        self.assertEqual(op.status, OneCOperation.STATUS_ATTENTION)

    def test_retry_resends_identical_json(self):
        order = self._order()
        api = MagicMock()
        api.create_or_update_order.side_effect = [
            OneCClientError("timeout", status_code=None),
            None,
        ]
        with self.assertRaises(OneCOrderSyncError):
            sync_order_to_onec(order.pk, paid=False, client=api)
        Order.objects.filter(pk=order.pk).update(created_at=timezone.now() - timedelta(hours=5))
        OneCOperation.objects.filter(order=order).update(next_attempt_at=None)
        api.create_or_update_order.side_effect = lambda p: self._ok(p, created=False)
        result = sync_order_to_onec(order.pk, paid=False, client=api)
        self.assertTrue(result["ok"])
        first, second = (c[0][0] for c in api.create_or_update_order.call_args_list)
        self.assertEqual(json.dumps(first, ensure_ascii=False), json.dumps(second, ensure_ascii=False))
        order.refresh_from_db()
        self.assertEqual(order.onec_sync_attempts, 2)

    def test_transient_failures_never_manual_until_max_age(self):
        """
        Этап 2: вместо «5 попыток → ручная сверка» — повторы по расписанию журнала;
        вмешательство — только если операция не завершилась за ONE_C_OPERATION_MAX_AGE_HOURS.
        """
        order = self._order()
        api = MagicMock()
        api.create_or_update_order.side_effect = OneCClientError("x", status_code=500)
        for _ in range(7):
            OneCOperation.objects.filter(order=order).update(next_attempt_at=None)
            with self.assertRaises(OneCOrderSyncError):
                sync_order_to_onec(order.pk, paid=False, client=api)
        op = OneCOperation.objects.get(order=order, kind=OneCOperation.KIND_CREATE_ORDER)
        self.assertEqual(op.attempts, 7)
        self.assertEqual(op.status, OneCOperation.STATUS_UNCERTAIN)
        order.refresh_from_db()
        self.assertEqual(order.onec_sync_status, Order.ONEC_SYNC_PENDING)

        OneCOperation.objects.filter(pk=op.pk).update(
            next_attempt_at=None, created_at=timezone.now() - timedelta(hours=73)
        )
        with self.assertRaises(OneCOrderSyncError):
            sync_order_to_onec(order.pk, paid=False, client=api)
        op.refresh_from_db()
        self.assertEqual(op.status, OneCOperation.STATUS_ATTENTION)
        self.assertEqual(op.last_error_code, "http_500_exhausted")

    def test_backoff_grows_and_is_jittered(self):
        from integrations.onec.operations import Failure, _delay_seconds

        net = Failure("timeout_or_network", "network", None, True, True, True, "replay")
        srv = Failure("http_429", "server", 429, True, False, True, "backoff")
        with self.settings(ONE_C_RETRY_BASE_SECONDS=30, ONE_C_RETRY_MAX_SECONDS=1800, ONE_C_UNCERTAIN_RECHECK_SECONDS=120):
            for attempt in range(1, 12):
                raw = min(30 * 2 ** (attempt - 1), 1800)
                values = {round(_delay_seconds(attempt, srv), 3) for _ in range(30)}
                self.assertTrue(all(raw / 2 <= v <= raw for v in values))
                self.assertGreater(len(values), 1)
                self.assertGreaterEqual(_delay_seconds(attempt, net), 120)

    def test_active_lease_blocks_parallel_send(self):
        order = self._order()
        OneCOperation.objects.create(
            kind=OneCOperation.KIND_CREATE_ORDER,
            business_key=f"create_order:{order.pk}",
            order=order,
            params={"paid": False},
            status=OneCOperation.STATUS_IN_PROGRESS,
            lease_token="other-worker",
            lease_until=timezone.now() + timedelta(minutes=10),
        )
        api = MagicMock()
        result = sync_order_to_onec(order.pk, paid=False, client=api)
        self.assertEqual(result["reason"], "sync_in_flight")
        api.create_or_update_order.assert_not_called()

    def test_legacy_snapshot_without_paid_not_resent(self):
        order = self._order()
        Order.objects.filter(pk=order.pk).update(
            onec_sync_status=Order.ONEC_SYNC_PENDING,
            onec_payload_snapshot={"orderId": str(order.pk), "items": []},
        )
        api = MagicMock()
        result = sync_order_to_onec(order.pk, paid=False, client=api)
        self.assertEqual(result["reason"], "legacy_snapshot")
        api.create_or_update_order.assert_not_called()

    def test_cancelled_order_never_created(self):
        order = self._order()
        self._cancel(order)
        api = MagicMock()
        result = sync_order_to_onec(order.pk, paid=False, client=api)
        self.assertEqual(result["reason"], "order_cancelled")
        api.create_or_update_order.assert_not_called()

    def test_late_payment_after_onec_cancel_goes_to_review(self):
        order = self._order(payment_type=Order.PAYMENT_ONLINE, payment_status=Order.PAYMENT_STATUS_PAID)
        Order.objects.filter(pk=order.pk).update(onec_sync_status=Order.ONEC_SYNC_CANCELLED)
        api = MagicMock()
        result = sync_order_to_onec(order.pk, paid=True, client=api)
        self.assertEqual(result["reason"], "cancelled_in_onec")
        api.create_or_update_order.assert_not_called()
        order.refresh_from_db()
        self.assertEqual(order.onec_sync_status, Order.ONEC_SYNC_PENDING_REVIEW)

    def test_duplicate_payment_event_sends_once(self):
        order = self._order(payment_type=Order.PAYMENT_ONLINE, payment_status=Order.PAYMENT_STATUS_PAID)
        api = MagicMock()
        api.create_or_update_order.side_effect = lambda p: self._ok(p, doc=DOC_SALE, posted=True)
        self.assertTrue(sync_order_to_onec(order.pk, paid=True, client=api)["ok"])
        self.assertTrue(sync_order_to_onec(order.pk, paid=True, client=api)["skipped"])
        self.assertEqual(api.create_or_update_order.call_count, 1)

    def test_onec_error_text_with_pii_not_stored(self):
        order = self._order()
        api = MagicMock()
        err = OneCClientError("x", status_code=422)
        err.onec_error = "Клиент Петров Пётр +7 900 555-00-11 не найден"
        api.create_or_update_order.side_effect = err
        with self.assertRaises(OneCOrderSyncError):
            sync_order_to_onec(order.pk, paid=False, client=api)
        order.refresh_from_db()
        self.assertNotIn("Петров", order.onec_last_error)
        self.assertNotIn("555", order.onec_last_error)
        self.assertTrue(order.onec_last_error.startswith("http_422"))

    def test_guest_one_word_name_blocked_with_reason(self):
        order = self._order(user=False)
        Order.objects.filter(pk=order.pk).update(full_name="Пётр")
        api = MagicMock()
        result = sync_order_to_onec(order.pk, paid=False, client=api)
        self.assertTrue(result["blocked"])
        api.register_partner.assert_not_called()
        order.refresh_from_db()
        self.assertEqual(order.onec_sync_status, Order.ONEC_SYNC_BLOCKED)
        self.assertIn("фамилия и имя", order.onec_last_error)

    def test_guest_registered_then_order_sent(self):
        order = self._order(user=False)
        api = MagicMock()
        api.register_partner.return_value = {"partnerId": CLIENT_ID, "created": True, "http_status": 201}
        api.create_or_update_order.side_effect = lambda p: self._ok(p)
        result = sync_order_to_onec(order.pk, paid=False, client=api)
        self.assertTrue(result["ok"])
        kwargs = api.register_partner.call_args.kwargs
        self.assertEqual((kwargs["last_name"], kwargs["first_name"]), ("Петров", "Пётр"))
        self.assertEqual(kwargs["phone"], "79005550011")
        self.assertEqual(api.create_or_update_order.call_args[0][0]["ClientId"], CLIENT_ID)


@override_settings(**ONEC_SETTINGS)
class OneCOrderCancelContractTests(_OrderFixture, TestCase):
    def setUp(self):
        self._setup_catalog()

    def _synced(self, *, paid=False, **kwargs):
        if paid:
            order = self._order(payment_type=Order.PAYMENT_ONLINE, payment_status=Order.PAYMENT_STATUS_PAID, **kwargs)
        else:
            order = self._order(**kwargs)
        api = MagicMock()
        api.create_or_update_order.side_effect = lambda p: self._ok(p, doc=DOC_SALE if paid else DOC_ORDER)
        self.assertTrue(sync_order_to_onec(order.pk, paid=paid, client=api)["ok"])
        order.refresh_from_db()
        return order

    def _cancel_ok(self, order, paid, **overrides):
        data = {
            "orderId": str(order.pk),
            "documentType": "ЗаказКлиента",
            "documentId": order.onec_document_id,
            "documentNumber": order.onec_document_number,
            "cancelled": True,
            "alreadyCancelled": False,
            "comment": "",
        }
        data.update(overrides)
        return data

    def test_cancel_uses_original_paid_after_till_payment(self):
        order = self._synced(paid=False)
        Order.objects.filter(pk=order.pk).update(payment_status=Order.PAYMENT_STATUS_PAID)
        self._cancel(order)
        api = MagicMock()
        api.cancel_order.side_effect = lambda **kw: self._cancel_ok(order, kw["paid"])
        result = cancel_order_in_onec(order.pk, client=api)
        self.assertTrue(result["ok"])
        api.cancel_order.assert_called_once_with(order_id=str(order.pk), paid=False)
        order.refresh_from_db()
        self.assertEqual(order.onec_sync_status, Order.ONEC_SYNC_CANCELLED)

    def test_cancel_online_paid_true(self):
        order = self._synced(paid=True)
        self._cancel(order)
        api = MagicMock()
        api.cancel_order.side_effect = lambda **kw: self._cancel_ok(order, kw["paid"])
        cancel_order_in_onec(order.pk, client=api)
        api.cancel_order.assert_called_once_with(order_id=str(order.pk), paid=True)

    def test_already_cancelled_is_success(self):
        order = self._synced()
        self._cancel(order)
        api = MagicMock()
        api.cancel_order.side_effect = lambda **kw: self._cancel_ok(
            order, False, cancelled=False, alreadyCancelled=True
        )
        self.assertTrue(cancel_order_in_onec(order.pk, client=api)["ok"])

    def test_unconfirmed_or_mismatched_response_goes_to_review(self):
        cases = {
            "cancel_not_confirmed": {"cancelled": False, "alreadyCancelled": False},
            "cancel_order_id_mismatch": {"orderId": "other"},
            "cancel_document_id_mismatch": {"documentId": OTHER_DOC},
        }
        for code, override in cases.items():
            with self.subTest(code=code):
                order = self._synced()
                doc_before = order.onec_document_id
                self._cancel(order)
                api = MagicMock()
                api.cancel_order.side_effect = lambda o=order, ov=override, **kw: self._cancel_ok(o, False, **ov)
                result = cancel_order_in_onec(order.pk, client=api)
                self.assertFalse(result["ok"])
                order.refresh_from_db()
                self.assertEqual(order.onec_sync_status, Order.ONEC_SYNC_PENDING_REVIEW)
                self.assertTrue(order.onec_last_error.startswith(code))
                self.assertEqual(order.onec_document_id, doc_before)

    def test_cancel_http_errors(self):
        table = {
            409: (Order.ONEC_SYNC_PENDING_REVIEW, False),
            500: (Order.ONEC_SYNC_PENDING, True),
            None: (Order.ONEC_SYNC_PENDING, True),
            # HTML/пустое 404 и 401 — конфигурация: отмена продолжится после исправления.
            404: (Order.ONEC_SYNC_PENDING, True),
            401: (Order.ONEC_SYNC_PENDING, True),
        }
        for status, (expected_status, retryable) in table.items():
            with self.subTest(status=status):
                order = self._synced()
                self._cancel(order)
                api = MagicMock()
                api.cancel_order.side_effect = OneCClientError("x", status_code=status)
                with self.assertRaises(OneCOrderSyncError) as ctx:
                    cancel_order_in_onec(order.pk, client=api)
                self.assertEqual(ctx.exception.retryable, retryable)
                order.refresh_from_db()
                self.assertEqual(order.onec_sync_status, expected_status)
                self.assertEqual(order.onec_sync_claim, "")

    def test_cancel_404_json_mismatch_needs_attention(self):
        """Инструкция: при 404 отмены сверить orderId и paid — автоматически не повторяем."""
        order = self._synced()
        self._cancel(order)
        api = MagicMock()
        err = OneCClientError("x", status_code=404)
        err.onec_error = "Заказ не найден"
        api.cancel_order.side_effect = err
        with self.assertRaises(OneCOrderSyncError) as ctx:
            cancel_order_in_onec(order.pk, client=api)
        self.assertFalse(ctx.exception.retryable)
        order.refresh_from_db()
        self.assertEqual(order.onec_sync_status, Order.ONEC_SYNC_PENDING_REVIEW)

    def test_409_not_retried_automatically(self):
        order = self._synced()
        self._cancel(order)
        api = MagicMock()
        api.cancel_order.side_effect = OneCClientError("x", status_code=409)
        with self.assertRaises(OneCOrderSyncError):
            cancel_order_in_onec(order.pk, client=api)
        again = cancel_order_in_onec(order.pk, client=api)
        self.assertEqual(again["reason"], "pending_review")
        self.assertEqual(api.cancel_order.call_count, 1)

    def test_cancel_waits_for_inflight_create(self):
        """Создание ушло и ещё не подтверждено → отмена ждёт его результата (без «оживления»)."""
        order = self._order()
        self._cancel(order)
        snapshot = {"orderId": str(order.pk), "paid": False}
        Order.objects.filter(pk=order.pk).update(
            onec_sync_status=Order.ONEC_SYNC_PENDING,
            onec_payload_snapshot=snapshot,
        )
        OneCOperation.objects.create(
            kind=OneCOperation.KIND_CREATE_ORDER,
            business_key=f"create_order:{order.pk}",
            order=order,
            params={"paid": False},
            request_payload=snapshot,
            attempts=1,
            ambiguous=True,
            status=OneCOperation.STATUS_IN_PROGRESS,
            lease_token="other-worker",
            lease_until=timezone.now() + timedelta(minutes=10),
        )
        api = MagicMock()
        with self.assertRaises(OneCOrderSyncError) as ctx:
            cancel_order_in_onec(order.pk, client=api)
        self.assertTrue(ctx.exception.retryable)
        self.assertEqual(ctx.exception.code, "waiting_create")
        api.cancel_order.assert_not_called()
        cancel_op = OneCOperation.objects.get(order=order, kind=OneCOperation.KIND_CANCEL_ORDER)
        self.assertEqual(cancel_op.status, OneCOperation.STATUS_RETRY)
        self.assertEqual(cancel_op.attempts, 0)

    def test_never_sent_order_not_cancelled_in_onec(self):
        order = self._order()
        self._cancel(order)
        api = MagicMock()
        result = cancel_order_in_onec(order.pk, client=api)
        self.assertEqual(result["reason"], "never_synced")
        api.cancel_order.assert_not_called()

    def test_legacy_unknown_paid_goes_to_review(self):
        order = self._order()
        self._cancel(order)
        Order.objects.filter(pk=order.pk).update(
            onec_sync_status=Order.ONEC_SYNC_PAID,
            onec_document_id=DOC_SALE,
            onec_order_document_id=DOC_ORDER,
            onec_payload_snapshot={"orderId": str(order.pk)},
        )
        api = MagicMock()
        result = cancel_order_in_onec(order.pk, client=api)
        self.assertEqual(result["reason"], "cancel_paid_unknown")
        api.cancel_order.assert_not_called()

    def test_not_cancelled_order_not_sent(self):
        order = self._synced()
        api = MagicMock()
        self.assertEqual(cancel_order_in_onec(order.pk, client=api)["reason"], "order_not_cancelled")
        api.cancel_order.assert_not_called()


@override_settings(**ONEC_SETTINGS)
class OneCRecoveryTests(_OrderFixture, TestCase):
    def setUp(self):
        self._setup_catalog()

    def test_reconcile_disabled_by_default(self):
        result = reconcile_onec_orders()
        self.assertEqual(result["reason"], "reconcile_disabled")

    @override_settings(ONE_C_RECONCILE_ENABLED=True, ONE_C_RECONCILE_SINCE="")
    def test_reconcile_requires_since(self):
        result = reconcile_onec_orders()
        self.assertEqual(result["reason"], "since_not_configured")

    def _since(self):
        return (timezone.now() - timedelta(days=1)).isoformat()

    def test_expired_lease_recovered_as_ambiguous_and_replayed(self):
        """Воркер умер после отправки: аренда истекла → проверка повтором того же JSON."""
        from integrations.onec.operations import dispatch_due_operations

        order = self._order()
        api = MagicMock()
        api.create_or_update_order.side_effect = lambda p: self._ok(p, created=False)
        op = OneCOperation.objects.create(
            kind=OneCOperation.KIND_CREATE_ORDER,
            business_key=f"create_order:{order.pk}",
            order=order,
            params={"paid": False},
            status=OneCOperation.STATUS_IN_PROGRESS,
            lease_token="dead-worker",
            lease_until=timezone.now() - timedelta(seconds=1),
        )
        sync_order_to_onec(order.pk, paid=False, client=api)  # строит снимок и отправляет
        op.refresh_from_db()
        self.assertEqual(op.status, OneCOperation.STATUS_SUCCEEDED)
        self.assertEqual(op.recoveries, 1)
        self.assertEqual(op.request_payload, api.create_or_update_order.call_args[0][0])
        self.assertEqual(dispatch_due_operations(client=api)["processed"], 0)

    def test_reconcile_creates_missing_operations_in_scope(self):
        old = self._order()
        Order.objects.filter(pk=old.pk).update(created_at=timezone.now() - timedelta(days=30))
        quiet_cash = self._order()
        Order.objects.filter(pk=quiet_cash.pk).update(created_at=timezone.now() - timedelta(hours=1))
        unpaid_online = self._order(payment_type=Order.PAYMENT_ONLINE)
        Order.objects.filter(pk=unpaid_online.pk).update(created_at=timezone.now() - timedelta(hours=1))
        review = self._order()
        Order.objects.filter(pk=review.pk).update(
            created_at=timezone.now() - timedelta(hours=1),
            updated_at=timezone.now() - timedelta(hours=1),
            onec_sync_status=Order.ONEC_SYNC_PENDING_REVIEW,
        )
        disabled = self._order()
        Order.objects.filter(pk=disabled.pk).update(
            created_at=timezone.now() - timedelta(hours=1), onec_sync_status=Order.ONEC_SYNC_DISABLED
        )
        fresh = self._order()
        with self.settings(ONE_C_RECONCILE_ENABLED=True, ONE_C_RECONCILE_SINCE=self._since()):
            stats = reconcile_onec_orders()
            again = reconcile_onec_orders()
        created = list(OneCOperation.objects.filter(kind=OneCOperation.KIND_CREATE_ORDER).values_list("order_id", flat=True))
        self.assertEqual(created, [quiet_cash.pk])
        self.assertEqual(stats["create_ops_created"], 1)
        self.assertEqual(again["create_ops_created"], 0)
        self.assertNotIn(fresh.pk, created)

    def test_reconcile_adds_cancel_for_locally_cancelled_synced_order(self):
        order = self._order()
        api = MagicMock()
        api.create_or_update_order.side_effect = lambda p: self._ok(p)
        sync_order_to_onec(order.pk, paid=False, client=api)
        self._cancel(order)
        Order.objects.filter(pk=order.pk).update(updated_at=timezone.now() - timedelta(hours=1))
        with self.settings(ONE_C_RECONCILE_ENABLED=True, ONE_C_RECONCILE_SINCE=self._since()):
            stats = reconcile_onec_orders()
        self.assertEqual(stats["cancel_ops_created"], 1)
        op = OneCOperation.objects.get(order=order, kind=OneCOperation.KIND_CANCEL_ORDER)
        self.assertEqual(op.status, OneCOperation.STATUS_PENDING)


@override_settings(
    CACHES={
        "default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"},
        "sessions": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"},
    },
    **ONEC_SETTINGS,
)
class OrderCreateSendMomentTests(TestCase):
    """Оформление: оплата в магазине → paid=false сразу; online — не отправляется до оплаты."""

    def setUp(self):
        from rest_framework.test import APIClient

        from apps.stores.models import Stock

        self.client = APIClient()
        cat = Category.objects.create(title="C", slug="moment-c")
        self.product = Product.objects.create(
            title="Case", slug="moment-p", category=cat, price=Decimal("500.00"), is_active=True, is_serial=False
        )
        self.store = Store.objects.create(
            name="S", slug="moment-s", address="a", city="c", is_active=True, onec_warehouse_id=WH
        )
        Stock.objects.create(product=self.product, store=self.store, quantity=5, reserved_quantity=0, onec_series_id="")

    def _create(self, payment_type):
        payload = {
            "from_cart": False,
            "full_name": "Тест Покупатель",
            "phone": "+79001234567",
            "email": "buyer@example.com" if payment_type == "online" else None,
            "delivery_type": "pickup",
            "delivery_address": {},
            "store": str(self.store.id),
            "payment_type": payment_type,
            "items": [{"product_id": str(self.product.id), "quantity": 1}],
            "total_amount": "500.00",
            "delivery_cost": "0",
            "bonus_used": "0",
            "consent_personal_data": True,
            "consent_offer": True,
            "consent_marketing": False,
        }
        with (
            patch("apps.orders.tasks.enqueue_order_sync") as enqueue,
            patch("apps.orders.tasks.send_order_notifications.delay"),
        ):
            with self.captureOnCommitCallbacks(execute=True):
                resp = self.client.post("/api/v1/orders/", payload, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.json()["id"], enqueue

    def test_in_store_enqueued_unpaid(self):
        order_id, enqueue = self._create("cash")
        enqueue.assert_called_once()
        self.assertEqual(str(enqueue.call_args.args[0]), str(order_id))
        self.assertIs(enqueue.call_args.kwargs["paid"], False)

    def test_online_not_enqueued_before_payment(self):
        _, enqueue = self._create("online")
        enqueue.assert_not_called()


@override_settings(**ONEC_SETTINGS)
class OneCManagementCommandsTests(_OrderFixture, TestCase):
    def setUp(self):
        self._setup_catalog()

    def test_report_is_read_only(self):
        from django.core.management import call_command

        order = self._order()
        Order.objects.filter(pk=order.pk).update(
            onec_sync_status=Order.ONEC_SYNC_PENDING_REVIEW, onec_last_error="http_409: conflict"
        )
        before = Order.objects.values().get(pk=order.pk)
        out = io.StringIO()
        call_command("onec_orders_report", "--json", stdout=out)
        report = json.loads(out.getvalue())
        self.assertEqual(report["counts"]["conflict_409"], 1)
        self.assertEqual(report["pending_review_codes"], {"http_409": 1})
        self.assertEqual(Order.objects.values().get(pk=order.pk), before)

    def test_retry_requires_confirm_and_refuses_cancelled(self):
        from django.core.management import call_command
        from django.core.management.base import CommandError

        order = self._order()
        Order.objects.filter(pk=order.pk).update(
            onec_sync_status=Order.ONEC_SYNC_PENDING_REVIEW,
            onec_payload_snapshot={"orderId": str(order.pk), "paid": False},
        )
        with patch("apps.orders.management.commands.onec_order_retry.sync_order_to_onec") as sync:
            call_command("onec_order_retry", "--order-number", order.order_number, stdout=io.StringIO())
            sync.assert_not_called()
            self._cancel(order)
            with self.assertRaises(CommandError):
                call_command("onec_order_retry", "--order-number", order.order_number, "--confirm")
            sync.assert_not_called()
