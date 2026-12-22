"""
Этап 2: полные сценарии обмена Ringoo ↔ 1С через журнал операций (OneCOperation).

Фейковая 1С подменяет только транспорт (OneCClient._http_open): настоящий клиент
проверяет HTTP-код, Content-Type и JSON. Фейк хранит состояние как 1С по контракту v2:
- SiteOrders/orders идемпотентен по orderId (повтор → 200, created=false, тот же документ);
- registrate — «найти или создать» по ФИО + телефону;
- cancel — повтор отмены → alreadyCancelled=true.
Сеть не используется; настоящая 1С не вызывается.
"""

from __future__ import annotations

import json
import urllib.error
import uuid
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.orders.models import OneCOperation, Order, OrderItem
from apps.orders.services import OrderCancelError, cancel_order_and_release_stock
from apps.products.models import Category, Product
from apps.stores.models import Stock, Store
from apps.users.models import UserProfile
from integrations.onec import operations
from integrations.onec.client import OneCClient
from integrations.onec.orders import (
    OneCOrderSyncError,
    cancel_order_in_onec,
    reconcile_onec_orders,
    schedule_order_sync,
    sync_order_to_onec,
)
from integrations.onec.registration import register_user_in_onec

User = get_user_model()

WH = "11111111-1111-4111-8111-111111111111"
BASE = "https://example.test/razrab/hs"

STAGE2_SETTINGS = dict(
    ONE_C_API_ENABLED=True,
    ONE_C_ORDER_SYNC_ENABLED=True,
    ONE_C_API_BASE_URL=BASE,
    ONE_C_LOGIN="site",
    ONE_C_PASSWORD="secret-pass",
    ONE_C_SYNC_CLAIM_STALE_SECONDS=900,
    ONE_C_RECONCILE_ENABLED=True,
    ONE_C_RECONCILE_QUIET_SECONDS=900,
    CACHES={
        "default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": "onec-stage2"},
        "sessions": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": "onec-stage2-s"},
    },
    DEBUG_TOOLBAR_CONFIG={"SHOW_TOOLBAR_CALLBACK": lambda request: False},
    ADMIN_OTP_ENABLED=False,
)


class WorkerKilled(Exception):
    """Имитация гибели воркера во время ожидания ответа 1С."""


class _Resp:
    def __init__(self, body: bytes, status: int, content_type: str = "application/json; charset=utf-8"):
        self._body = body
        self.status = status
        self.headers = {"Content-Type": content_type}

    def read(self, n: int = -1):
        return self._body if n is None or n < 0 else self._body[:n]

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def _http_error(url: str, code: int, body: bytes = b"", content_type: str = "text/html"):
    import io

    return urllib.error.HTTPError(url, code, "err", hdrs={"Content-Type": content_type}, fp=io.BytesIO(body))


class FakeOneC:
    """
    Состояние 1С + инъекция сбоев по endpoint'ам. Сбои:
    timeout / connection — запрос до 1С не дошёл;
    lost — 1С выполнила запрос, ответ потерян (тайм-аут);
    lost_502 — 1С выполнила, шлюз вернул 502;
    crash — 1С выполнила, воркер Ringoo погиб;
    html / empty / badjson / wrong_ctype — 1С выполнила, ответ испорчен;
    int (HTTP-код) — HTML-ошибка без выполнения; ("json_error", code, text) — JSON-ошибка 1С;
    wrong_order_id — ответ с чужим orderId.
    """

    ENDPOINTS = {
        "SiteOrders/orders/cancel": "cancel",
        "SiteOrders/orders": "orders",
        "SiteRegistration/registrate": "registrate",
    }

    def __init__(self):
        self.documents: dict[str, dict] = {}
        self.partners: dict[tuple, str] = {}
        self.calls: list[tuple[str, dict]] = []
        self.faults: dict[str, list] = {"registrate": [], "orders": [], "cancel": []}
        self.on_request = None
        self._seq = 0

    def fail(self, endpoint: str, *faults) -> None:
        self.faults[endpoint].extend(faults)

    def calls_to(self, endpoint: str) -> list[dict]:
        return [body for ep, body in self.calls if ep == endpoint]

    # --- транспорт ---

    def open(self, client, request):
        url = request.full_url
        endpoint = next((ep for suffix, ep in self.ENDPOINTS.items() if url.endswith(suffix)), None)
        assert endpoint, url
        assert url.startswith("https://"), url
        assert (request.get_header("Authorization") or "").startswith("Basic ")
        body = json.loads(request.data.decode("utf-8"))
        self.calls.append((endpoint, body))
        if self.on_request is not None:
            self.on_request(endpoint, body)
        fault = self.faults[endpoint].pop(0) if self.faults[endpoint] else None
        if fault == "timeout":
            raise TimeoutError()
        if fault == "connection":
            raise urllib.error.URLError("connection refused")
        if isinstance(fault, int):
            raise _http_error(url, fault, b"<html>error</html>")
        if isinstance(fault, tuple) and fault[0] == "json_error":
            payload = json.dumps({"error": fault[2]}, ensure_ascii=False).encode()
            raise _http_error(url, fault[1], payload, "application/json; charset=utf-8")

        status, data = getattr(self, f"_handle_{endpoint}")(url, body)

        if fault == "lost":
            raise TimeoutError()
        if fault == "lost_502":
            raise _http_error(url, 502)
        if fault == "crash":
            raise WorkerKilled()
        if fault == "html":
            return _Resp(b"<html>ok</html>", status, "text/html")
        if fault == "empty":
            return _Resp(b"", status)
        if fault == "badjson":
            return _Resp(b'{"orderId": ', status)
        if fault == "wrong_ctype":
            return _Resp(json.dumps(data).encode(), status, "text/plain")
        if fault == "wrong_order_id":
            data = {**data, "orderId": "someone-else"}
        return _Resp(json.dumps(data, ensure_ascii=False).encode("utf-8"), status)

    # --- поведение 1С по контракту ---

    def _handle_registrate(self, url, body):
        key = (body["lastName"], body["firstName"], body.get("middleName", ""), body["phone"])
        if key in self.partners:
            return 200, {"partnerId": self.partners[key], "created": False}
        partner_id = str(uuid.uuid4())
        self.partners[key] = partner_id
        return 201, {"partnerId": partner_id, "created": True}

    def _handle_orders(self, url, body):
        doc = self.documents.get(body["orderId"])
        if doc is not None:
            if doc["payload"] != body:
                raise _http_error(
                    url, 409, json.dumps({"error": "расхождение с принятым заказом"}).encode(), "application/json"
                )
            return 200, self._doc_view(doc, created=False)
        self._seq += 1
        doc = {
            "payload": body,
            "documentId": str(uuid.uuid4()),
            "documentNumber": f"0000-{self._seq:06d}",
            "documentType": "РеализацияТоваровУслуг" if body["paid"] else "ЗаказКлиента",
            "cancelled": False,
            "issued": False,
        }
        self.documents[body["orderId"]] = doc
        return 201, self._doc_view(doc, created=True)

    @staticmethod
    def _doc_view(doc, *, created: bool) -> dict:
        return {
            "orderId": doc["payload"]["orderId"],
            "documentType": doc["documentType"],
            "documentId": doc["documentId"],
            "documentNumber": doc["documentNumber"],
            "created": created,
            "posted": False,
        }

    def _handle_cancel(self, url, body):
        doc = self.documents.get(body["orderId"])
        if doc is None or doc["payload"]["paid"] != body["paid"]:
            raise _http_error(url, 404, json.dumps({"error": "Заказ не найден"}).encode(), "application/json")
        if doc["issued"]:
            raise _http_error(url, 409, json.dumps({"error": "Заказ выдан"}).encode(), "application/json")
        already = doc["cancelled"]
        doc["cancelled"] = True
        return 200, {
            "orderId": body["orderId"],
            "documentType": doc["documentType"],
            "documentId": doc["documentId"],
            "documentNumber": doc["documentNumber"],
            "cancelled": not already,
            "alreadyCancelled": already,
            "comment": "Заказ отменен клиентом на сайте.",
        }


@override_settings(**STAGE2_SETTINGS)
class _Stage2Base(TestCase):
    def setUp(self):
        cache.clear()
        self.fake = FakeOneC()
        patcher = patch.object(OneCClient, "_http_open", autospec=True, side_effect=self.fake.open)
        patcher.start()
        self.addCleanup(patcher.stop)
        cat = Category.objects.create(title="C", slug="s2-c")
        self.store = Store.objects.create(name="S", slug="s2-s", address="a", city="c", onec_warehouse_id=WH)
        self.product = Product.objects.create(
            title="P", slug="s2-p", category=cat, price=Decimal("1000.00"), onec_code="00-00000031", is_active=True
        )
        self.stock = Stock.objects.create(
            product=self.product, store=self.store, quantity=10, reserved_quantity=0, onec_series_id=""
        )
        self.user = User.objects.create_user(phone="79005550011", password="pass12345")
        UserProfile.objects.create(user=self.user, first_name="Пётр", last_name="Петров")

    # --- фикстуры ---

    def _order(self, *, payment_type=Order.PAYMENT_CASH, paid=False, guest=False, qty=2):
        order = Order.objects.create(
            user=None if guest else self.user,
            full_name="Петров Пётр",
            phone="+79005550011",
            delivery_type=Order.DELIVERY_PICKUP,
            store=self.store,
            payment_type=payment_type,
            payment_status=Order.PAYMENT_STATUS_PAID if paid else Order.PAYMENT_STATUS_UNPAID,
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

    def _op(self, order, kind=OneCOperation.KIND_CREATE_ORDER):
        return OneCOperation.objects.get(order=order, kind=kind)

    def _make_due(self, **filters):
        OneCOperation.objects.filter(status__in=OneCOperation.ACTIVE_STATUSES, **filters).update(next_attempt_at=None)

    def _dispatch(self, rounds: int = 1):
        stats = None
        for _ in range(rounds):
            self._make_due()
            stats = operations.dispatch_due_operations()
        return stats

    def _schedule(self, order, *, paid):
        with self.captureOnCommitCallbacks(execute=True):
            schedule_order_sync(Order.objects.get(pk=order.pk), paid=paid)

    def _request_cancel(self, order, *, execute=False, allow_paid=False):
        with self.captureOnCommitCallbacks(execute=execute):
            return cancel_order_and_release_stock(
                Order.objects.get(pk=order.pk), reason="user_cancel", allow_paid=allow_paid
            )

    def _reserved(self) -> int:
        self.stock.refresh_from_db()
        return self.stock.reserved_quantity


class CriticalLostResponseTests(_Stage2Base):
    """1С создала документ, Ringoo получил тайм-аут; восстановление — многократно, с рестартами."""

    def test_document_created_but_timeout_recovers_to_exactly_one_document(self):
        order = self._order()

        # 1. Первая отправка: 1С создала документ, ответ потерян.
        self.fake.fail("orders", "lost")
        with self.assertRaises(OneCOrderSyncError) as ctx:
            sync_order_to_onec(order.pk, paid=False)
        self.assertTrue(ctx.exception.retryable)
        self.assertEqual(len(self.fake.documents), 1)
        op = self._op(order)
        self.assertEqual(op.status, OneCOperation.STATUS_UNCERTAIN)
        self.assertTrue(op.ambiguous)
        snapshot = op.request_payload
        order.refresh_from_db()
        self.assertEqual(order.onec_sync_status, Order.ONEC_SYNC_PENDING)
        self.assertEqual(order.onec_payload_snapshot, snapshot)

        # 2. Дубли задач до срока проверки — ни одного запроса в 1С.
        for _ in range(3):
            self.assertEqual(operations.process_operation(op.pk)["reason"], "not_due")
            sync_order_to_onec(order.pk, paid=False)
        self.assertEqual(len(self.fake.calls_to("orders")), 1)

        # 3. Проверка повтором: воркер погибает после того, как 1С получила запрос.
        self.fake.fail("orders", "crash")
        stats = self._dispatch()
        self.assertEqual(stats["failed"], 1)
        op.refresh_from_db()
        self.assertEqual(op.status, OneCOperation.STATUS_IN_PROGRESS)

        # 4. Пока аренда жива, параллельные задачи не отправляют запрос.
        self.assertEqual(operations.process_operation(op.pk)["reason"], "busy")
        self.assertEqual(operations.dispatch_due_operations()["processed"], 0)

        # 5. Рестарт: аренда истекла → восстановление → повтор того же JSON.
        OneCOperation.objects.filter(pk=op.pk).update(lease_until=timezone.now() - timedelta(seconds=1))
        stats = operations.dispatch_due_operations()
        self.assertEqual(stats["recovered"], 1)
        self.assertEqual(stats["succeeded"], 1)

        # 6. Ещё повторы, сверка, задачи — ничего не меняют.
        for _ in range(3):
            self._dispatch()
            operations.process_operation(op.pk)
            sync_order_to_onec(order.pk, paid=False)
            reconcile_onec_orders()

        self.assertEqual(len(self.fake.documents), 1)
        bodies = self.fake.calls_to("orders")
        self.assertEqual(len(bodies), 3)
        self.assertTrue(all(b == snapshot for b in bodies))
        self.assertEqual(OneCOperation.objects.filter(order=order).count(), 1)
        op.refresh_from_db()
        self.assertEqual(op.status, OneCOperation.STATUS_SUCCEEDED)
        self.assertEqual(op.recoveries, 1)
        self.assertEqual(op.attempts, 3)
        self.assertFalse(op.result["created"])
        doc = self.fake.documents[snapshot["orderId"]]
        order.refresh_from_db()
        self.assertEqual(order.onec_sync_status, Order.ONEC_SYNC_SYNCED)
        self.assertEqual(order.onec_document_id, doc["documentId"])
        self.assertEqual(order.onec_document_number, doc["documentNumber"])
        self.assertEqual(order.onec_document_type, "ЗаказКлиента")
        self.assertEqual(order.onec_order_document_id, doc["documentId"])
        self.assertIs(order.onec_paid, False)
        self.assertEqual(order.onec_last_error, "")


class RegistrationScenarioTests(_Stage2Base):
    def _fresh_user(self, phone="79001112233", last="Иванов", first="Иван"):
        user = User.objects.create_user(phone=phone, password="pass12345")
        UserProfile.objects.create(user=user, first_name=first, last_name=last)
        return user

    def test_1_new_buyer_created_and_saved(self):
        user = self._fresh_user()
        result = register_user_in_onec(user)
        user.refresh_from_db()
        self.assertTrue(result.created)
        self.assertEqual(user.onec_partner_id, result.partner_id)
        self.assertEqual(user.onec_partner_status, User.ONEC_PARTNER_SYNCED)
        self.assertEqual(
            self.fake.calls_to("registrate"), [{"lastName": "Иванов", "firstName": "Иван", "phone": "79001112233"}]
        )

    def test_2_existing_partner_found(self):
        self.fake.partners[("Иванов", "Иван", "", "79001112233")] = existing = str(uuid.uuid4())
        user = self._fresh_user()
        result = register_user_in_onec(user)
        user.refresh_from_db()
        self.assertFalse(result.created)
        self.assertEqual(user.onec_partner_id, existing)

    def test_3_repeat_registration_no_http(self):
        user = self._fresh_user()
        register_user_in_onec(user)
        for _ in range(3):
            self.assertTrue(register_user_in_onec(user, force=True).skipped)
        self._dispatch()
        self.assertEqual(len(self.fake.calls_to("registrate")), 1)

    def test_4_concurrent_registration_single_request(self):
        user = self._fresh_user()
        nested = []

        def reenter(endpoint, body):
            if endpoint == "registrate" and not nested:
                nested.append(register_user_in_onec(user))
                nested.append(operations.dispatch_due_operations())

        self.fake.on_request = reenter
        register_user_in_onec(user)
        self.assertTrue(nested[0].skipped)
        self.assertEqual(nested[1]["processed"], 0)
        self.assertEqual(len(self.fake.calls_to("registrate")), 1)
        self.assertEqual(len(self.fake.partners), 1)

    def test_5_timeout_before_response_then_auto_retry(self):
        user = self._fresh_user()
        self.fake.fail("registrate", "timeout")
        result = register_user_in_onec(user)
        self.assertIsNone(result.partner_id)
        op = OneCOperation.objects.get(user=user)
        self.assertEqual(op.status, OneCOperation.STATUS_UNCERTAIN)
        self._dispatch()
        user.refresh_from_db()
        self.assertTrue(user.onec_partner_id)
        self.assertEqual(len(self.fake.partners), 1)

    def test_6_and_7_created_but_lost_rechecked_by_same_request(self):
        user = self._fresh_user()
        self.fake.fail("registrate", "lost", "lost_502")
        register_user_in_onec(user)
        self.assertEqual(len(self.fake.partners), 1)
        self._dispatch()  # 502 после выполнения — снова неоднозначно
        op = OneCOperation.objects.get(user=user)
        self.assertEqual(op.status, OneCOperation.STATUS_UNCERTAIN)
        self._dispatch()
        op.refresh_from_db()
        user.refresh_from_db()
        self.assertEqual(op.status, OneCOperation.STATUS_SUCCEEDED)
        self.assertFalse(op.result["created"])
        self.assertEqual(user.onec_partner_id, next(iter(self.fake.partners.values())))
        self.assertEqual(len(self.fake.partners), 1)
        first = self.fake.calls_to("registrate")[0]
        self.assertTrue(all(body == first for body in self.fake.calls_to("registrate")))

    def test_8_partner_id_restored_for_guest_order(self):
        order = self._order(guest=True)
        self.fake.fail("registrate", "lost")
        with self.assertRaises(OneCOrderSyncError):
            sync_order_to_onec(order.pk, paid=False)
        self.assertEqual(self.fake.calls_to("orders"), [])
        self._dispatch(rounds=2)
        order.refresh_from_db()
        partner_id = next(iter(self.fake.partners.values()))
        self.assertEqual(order.onec_client_id, partner_id)
        self.assertEqual(order.onec_sync_status, Order.ONEC_SYNC_SYNCED)
        self.assertEqual(self.fake.calls_to("orders")[0]["ClientId"], partner_id)
        self.assertEqual(len(self.fake.documents), 1)

    def test_user_partner_reused_for_next_orders(self):
        first = self._order()
        second = self._order()
        self._schedule(first, paid=False)
        self._schedule(second, paid=False)
        self.assertEqual(len(self.fake.calls_to("registrate")), 1)
        client_ids = {body["ClientId"] for body in self.fake.calls_to("orders")}
        self.user.refresh_from_db()
        self.assertEqual(client_ids, {self.user.onec_partner_id})


class OrderScenarioTests(_Stage2Base):
    def test_1_online_sent_only_after_payment(self):
        order = self._order(payment_type=Order.PAYMENT_ONLINE)
        with self.captureOnCommitCallbacks(execute=True):
            self.assertIsNone(schedule_order_sync(order, paid=False))
        self._dispatch()
        self.assertEqual(self.fake.calls_to("orders"), [])
        Order.objects.filter(pk=order.pk).update(payment_status=Order.PAYMENT_STATUS_PAID)
        self._schedule(order, paid=True)
        body = self.fake.calls_to("orders")[0]
        self.assertIs(body["paid"], True)
        order.refresh_from_db()
        self.assertEqual(order.onec_sync_status, Order.ONEC_SYNC_PAID)
        self.assertEqual(order.onec_document_type, "РеализацияТоваровУслуг")

    def test_2_in_store_payment_sent_unpaid(self):
        order = self._order()
        self._schedule(order, paid=False)
        self.assertIs(self.fake.calls_to("orders")[0]["paid"], False)
        order.refresh_from_db()
        self.assertEqual(order.onec_sync_status, Order.ONEC_SYNC_SYNCED)

    def test_3_repeated_payment_event_single_document(self):
        order = self._order(payment_type=Order.PAYMENT_ONLINE, paid=True)
        from apps.orders.tasks import enqueue_order_sync

        for _ in range(3):
            with self.captureOnCommitCallbacks(execute=True):
                enqueue_order_sync(order.pk, paid=True)
        self.assertEqual(len(self.fake.calls_to("orders")), 1)
        self.assertEqual(OneCOperation.objects.filter(order=order).count(), 1)

    def test_4_requeued_task_after_success_no_http(self):
        from apps.orders.tasks import process_onec_operation_task, sync_order_to_onec_task

        order = self._order()
        self._schedule(order, paid=False)
        op = self._op(order)
        for _ in range(3):
            process_onec_operation_task.delay(str(op.pk))
            sync_order_to_onec_task.delay(str(order.pk), paid=False)
        self.assertEqual(len(self.fake.calls_to("orders")), 1)

    def test_6_lost_response_502_after_create(self):
        order = self._order()
        self.fake.fail("orders", "lost_502")
        self._schedule(order, paid=False)
        self.assertEqual(self._op(order).status, OneCOperation.STATUS_UNCERTAIN)
        self._dispatch()
        self.assertEqual(self._op(order).status, OneCOperation.STATUS_SUCCEEDED)
        self.assertEqual(len(self.fake.documents), 1)

    def test_7_worker_restart_before_http(self):
        """Воркер погиб до отправки (attempts=0): повтор не считается неоднозначным."""
        order = self._order()
        with self.captureOnCommitCallbacks(execute=False):
            schedule_order_sync(order, paid=False)
        op = self._op(order)
        OneCOperation.objects.filter(pk=op.pk).update(
            status=OneCOperation.STATUS_IN_PROGRESS, lease_token="dead", lease_until=timezone.now() - timedelta(1)
        )
        self.assertEqual(operations.dispatch_due_operations()["succeeded"], 1)
        op.refresh_from_db()
        self.assertFalse(op.ambiguous)
        self.assertEqual(op.recoveries, 1)
        self.assertEqual(len(self.fake.documents), 1)

    def test_8_broker_down_operation_survives_in_db(self):
        order = self._order()
        with patch("apps.orders.tasks.process_onec_operation_task.delay", side_effect=ConnectionError("redis down")):
            self._schedule(order, paid=False)
        self.assertEqual(self.fake.calls, [])
        self.assertEqual(self._op(order).status, OneCOperation.STATUS_PENDING)
        from apps.orders.tasks import dispatch_onec_operations_task

        dispatch_onec_operations_task.delay()
        self.assertEqual(self._op(order).status, OneCOperation.STATUS_SUCCEEDED)
        self.assertEqual(len(self.fake.documents), 1)

    def test_9_recovers_after_temporary_unavailability_with_breaker(self):
        orders = [self._order() for _ in range(4)]
        with self.captureOnCommitCallbacks(execute=False):
            for order in orders:
                schedule_order_sync(order, paid=False)
        self.fake.fail("orders", 503, "connection", "timeout")
        stats = self._dispatch()
        self.assertTrue(stats.get("breaker_open"))
        self.assertEqual(len(self.fake.calls_to("orders")), 3)
        for order in orders:
            order.refresh_from_db()
            self.assertEqual(order.onec_sync_status, Order.ONEC_SYNC_PENDING)
        self._dispatch()
        for order in orders:
            order.refresh_from_db()
            self.assertEqual(order.onec_sync_status, Order.ONEC_SYNC_SYNCED)
        self.assertEqual(len(self.fake.documents), 4)

    def test_10_snapshot_is_immutable_across_retries(self):
        order = self._order()
        self.fake.fail("orders", "timeout")
        self._schedule(order, paid=False)
        first = self.fake.calls_to("orders")[0]
        Order.objects.filter(pk=order.pk).update(full_name="Другое Имя", total_amount=Decimal("1.00"))
        OrderItem.objects.filter(order=order).update(price=Decimal("1.00"), item_total=Decimal("2.00"))
        self._dispatch()
        second = self.fake.calls_to("orders")[1]
        self.assertEqual(json.dumps(first, ensure_ascii=False), json.dumps(second, ensure_ascii=False))
        order.refresh_from_db()
        self.assertEqual(order.onec_payload_snapshot, first)

    def test_11_no_duplicate_documents_under_all_entry_points(self):
        order = self._order()
        self.fake.fail("orders", "lost", "lost", "html")
        from apps.orders.tasks import enqueue_order_sync, sync_order_to_onec_task

        for _ in range(4):
            with self.captureOnCommitCallbacks(execute=True):
                enqueue_order_sync(order.pk, paid=False)
            sync_order_to_onec_task.delay(str(order.pk), paid=False)
            self._dispatch()
            reconcile_onec_orders()
        self.assertEqual(len(self.fake.documents), 1)
        self.assertEqual(OneCOperation.objects.filter(order=order).count(), 1)
        self.assertEqual(self._op(order).status, OneCOperation.STATUS_SUCCEEDED)

    def test_12_invalid_warehouse_uuid_blocked_without_http(self):
        Store.objects.filter(pk=self.store.pk).update(onec_warehouse_id="not-a-uuid")
        order = self._order()
        self._schedule(order, paid=False)
        self._dispatch()
        self.assertEqual(self.fake.calls_to("orders"), [])
        self.assertEqual(self._op(order).status, OneCOperation.STATUS_FAILED)
        order.refresh_from_db()
        self.assertEqual(order.onec_sync_status, Order.ONEC_SYNC_BLOCKED)

    def test_13_invalid_series_uuid_blocked_without_http(self):
        order = self._order(qty=1)
        OrderItem.objects.filter(order=order).update(onec_series_id="imei-not-uuid")
        self._schedule(order, paid=False)
        self.assertEqual(self.fake.calls_to("orders"), [])
        self.assertEqual(self._op(order).status, OneCOperation.STATUS_FAILED)

    def test_14_and_15_business_rejection_422_not_retried(self):
        for text in ("Номенклатура с кодом не найдена", "reserveAllocations не совпадает с items"):
            with self.subTest(text=text):
                order = self._order()
                self.fake.fail("orders", ("json_error", 422, text))
                self._schedule(order, paid=False)
                op = self._op(order)
                self.assertEqual(op.status, OneCOperation.STATUS_REJECTED)
                self._dispatch(rounds=2)
                self.assertEqual(
                    len([b for b in self.fake.calls_to("orders") if b["orderId"] == op.request_payload["orderId"]]), 1
                )
                order.refresh_from_db()
                self.assertEqual(order.onec_sync_status, Order.ONEC_SYNC_ERROR)

    def test_max_age_turns_transient_into_attention(self):
        order = self._order()
        self.fake.fail("orders", 503)
        self._schedule(order, paid=False)
        OneCOperation.objects.filter(order=order).update(created_at=timezone.now() - timedelta(hours=80))
        self.fake.fail("orders", 503)
        self._dispatch()
        op = self._op(order)
        self.assertEqual(op.status, OneCOperation.STATUS_ATTENTION)
        self.assertEqual(op.last_error_code, "http_503_exhausted")
        self._dispatch()
        self.assertEqual(len(self.fake.calls_to("orders")), 2)


class HttpErrorMatrixTests(_Stage2Base):
    """Каждый тип ответа → состояние операции → итог после автоматических повторов."""

    CASES = {
        # сбой: (статус операции после попытки, документ в 1С, итог после повторов)
        ("json_error", 400, "Некорректный запрос"): (OneCOperation.STATUS_REJECTED, 0, OneCOperation.STATUS_REJECTED),
        401: (OneCOperation.STATUS_RETRY, 0, OneCOperation.STATUS_SUCCEEDED),
        403: (OneCOperation.STATUS_RETRY, 0, OneCOperation.STATUS_SUCCEEDED),
        404: (OneCOperation.STATUS_RETRY, 0, OneCOperation.STATUS_SUCCEEDED),
        ("json_error", 409, "Конфликт"): (OneCOperation.STATUS_ATTENTION, 0, OneCOperation.STATUS_ATTENTION),
        ("json_error", 422, "Неверная ссылка"): (OneCOperation.STATUS_REJECTED, 0, OneCOperation.STATUS_REJECTED),
        500: (OneCOperation.STATUS_UNCERTAIN, 0, OneCOperation.STATUS_SUCCEEDED),
        502: (OneCOperation.STATUS_UNCERTAIN, 0, OneCOperation.STATUS_SUCCEEDED),
        503: (OneCOperation.STATUS_UNCERTAIN, 0, OneCOperation.STATUS_SUCCEEDED),
        504: (OneCOperation.STATUS_UNCERTAIN, 0, OneCOperation.STATUS_SUCCEEDED),
        "timeout": (OneCOperation.STATUS_UNCERTAIN, 0, OneCOperation.STATUS_SUCCEEDED),
        "connection": (OneCOperation.STATUS_UNCERTAIN, 0, OneCOperation.STATUS_SUCCEEDED),
        "empty": (OneCOperation.STATUS_UNCERTAIN, 1, OneCOperation.STATUS_SUCCEEDED),
        "html": (OneCOperation.STATUS_UNCERTAIN, 1, OneCOperation.STATUS_SUCCEEDED),
        "badjson": (OneCOperation.STATUS_UNCERTAIN, 1, OneCOperation.STATUS_SUCCEEDED),
        "wrong_ctype": (OneCOperation.STATUS_UNCERTAIN, 1, OneCOperation.STATUS_SUCCEEDED),
    }

    def test_create_order_error_matrix(self):
        for fault, (after_first, docs, final) in self.CASES.items():
            with self.subTest(fault=fault):
                self.fake.documents.clear()
                order = self._order()
                self.fake.fail("orders", fault)
                self._schedule(order, paid=False)
                op = self._op(order)
                self.assertEqual(op.status, after_first)
                self.assertEqual(len(self.fake.documents), docs)
                self.assertEqual(op.lease_token, "")
                self._dispatch(rounds=2)
                op.refresh_from_db()
                self.assertEqual(op.status, final)
                self.assertLessEqual(len(self.fake.documents), 1)
                orders_sent = [b for b in self.fake.calls_to("orders") if b["orderId"] == op.request_payload["orderId"]]
                self.assertTrue(all(b == op.request_payload for b in orders_sent))
                if final == OneCOperation.STATUS_SUCCEEDED:
                    self.assertEqual(len(self.fake.documents), 1)
                else:
                    self.assertEqual(len(orders_sent), 1, "без автоматических повторов")

    def test_secrets_never_logged(self):
        order = self._order()
        self.fake.fail("orders", 401, "timeout")
        with self.assertLogs("integrations.onec", level="INFO") as logs:
            self._schedule(order, paid=False)
            self._dispatch(rounds=2)
        text = "\n".join(logs.output)
        self.assertNotIn("secret-pass", text)
        self.assertNotIn("Basic ", text)
        self.assertNotIn("79005550011", text)
        self.assertNotIn("Петров", text)
        self.assertIn("onec_op op=", text)


class CancelScenarioTests(_Stage2Base):
    def _synced(self, **kwargs):
        order = self._order(**kwargs)
        self._schedule(order, paid=kwargs.get("paid", False) and kwargs.get("payment_type") == Order.PAYMENT_ONLINE)
        order.refresh_from_db()
        self.assertTrue(order.onec_document_id)
        return order

    def _assert_cancelled_once(self, order):
        order.refresh_from_db()
        self.assertTrue(order.is_cancelled())
        self.assertEqual(order.cancel_request_status, "")
        self.assertEqual(order.onec_sync_status, Order.ONEC_SYNC_CANCELLED)
        self.assertEqual(self._reserved(), 0)
        self.assertEqual(sum(d["cancelled"] for d in self.fake.documents.values()), 1)

    def test_1_success_reserve_released_only_after_confirmation(self):
        order = self._synced()
        self.assertEqual(self._reserved(), 2)
        self._request_cancel(order)
        order.refresh_from_db()
        self.assertFalse(order.is_cancelled())
        self.assertEqual(order.cancel_request_status, Order.CANCEL_REQUEST_PENDING)
        self.assertEqual(self._reserved(), 2, "резерв держится до подтверждения 1С")
        self._dispatch()
        self._assert_cancelled_once(order)
        self.assertEqual(
            self.fake.calls_to("cancel"), [{"orderId": self.fake.calls_to("orders")[0]["orderId"], "paid": False}]
        )

    def test_2_repeated_cancel_requests(self):
        order = self._synced()
        for _ in range(3):
            self._request_cancel(order)
        self.assertEqual(OneCOperation.objects.filter(order=order, kind=OneCOperation.KIND_CANCEL_ORDER).count(), 1)
        self._dispatch()
        for _ in range(2):
            self._request_cancel(order)
            cancel_order_in_onec(order.pk)
        self._dispatch()
        self._assert_cancelled_once(order)
        self.assertEqual(len(self.fake.calls_to("cancel")), 1)

    def test_3_already_cancelled_is_success(self):
        order = self._synced()
        next(iter(self.fake.documents.values()))["cancelled"] = True
        self._request_cancel(order, execute=True)
        order.refresh_from_db()
        self.assertTrue(order.is_cancelled())
        self.assertTrue(self._op(order, OneCOperation.KIND_CANCEL_ORDER).result["alreadyCancelled"])
        self.assertEqual(self._reserved(), 0)

    def test_4_mismatched_order_id_not_confirmed(self):
        order = self._synced()
        self.fake.fail("cancel", "wrong_order_id")
        self._request_cancel(order, execute=True)
        order.refresh_from_db()
        self.assertFalse(order.is_cancelled())
        self.assertEqual(self._reserved(), 2)
        self.assertEqual(self._op(order, OneCOperation.KIND_CANCEL_ORDER).status, OneCOperation.STATUS_ATTENTION)
        self.assertEqual(order.onec_sync_status, Order.ONEC_SYNC_PENDING_REVIEW)

    def test_5_and_11_timeout_and_lost_response_recovered(self):
        for fault in ("timeout", "lost", "lost_502"):
            with self.subTest(fault=fault):
                order = self._synced()
                self.fake.fail("cancel", fault)
                self._request_cancel(order, execute=True)
                order.refresh_from_db()
                self.assertFalse(order.is_cancelled())
                self.assertEqual(
                    self._op(order, OneCOperation.KIND_CANCEL_ORDER).status, OneCOperation.STATUS_UNCERTAIN
                )
                reserved_before = self._reserved()
                self._dispatch()
                order.refresh_from_db()
                self.assertTrue(order.is_cancelled())
                self.assertEqual(self._reserved(), reserved_before - 2)
                op = self._op(order, OneCOperation.KIND_CANCEL_ORDER)
                self.assertEqual(op.status, OneCOperation.STATUS_SUCCEEDED)

    def test_6_onec_unavailable_cancel_waits_then_completes(self):
        order = self._synced()
        self.fake.fail("cancel", 503, "connection", 401)
        self._request_cancel(order, execute=True)
        self._dispatch(rounds=2)
        order.refresh_from_db()
        self.assertFalse(order.is_cancelled())
        self.assertEqual(self._reserved(), 2)
        self._dispatch()
        self._assert_cancelled_once(order)

    def test_7_cancel_during_inflight_create(self):
        order = self._order()
        self.fake.fail("orders", "lost")
        self._schedule(order, paid=False)
        self._request_cancel(order, execute=True)
        cancel_op = self._op(order, OneCOperation.KIND_CANCEL_ORDER)
        self.assertEqual(cancel_op.last_error_code, "waiting_create")
        self.assertEqual(self.fake.calls_to("cancel"), [])
        self._dispatch(rounds=2)
        self._assert_cancelled_once(order)
        self.assertEqual(len(self.fake.documents), 1)
        self.assertEqual(self._op(order).status, OneCOperation.STATUS_SUCCEEDED)

    def test_7b_cancel_before_create_was_sent_is_local(self):
        order = self._order()
        with self.captureOnCommitCallbacks(execute=False):
            schedule_order_sync(order, paid=False)
        with patch("apps.orders.tasks.enqueue_order_cancel"):
            self._request_cancel(order, execute=True)
        order.refresh_from_db()
        self.assertTrue(order.is_cancelled())
        self.assertEqual(self._reserved(), 0)
        self.assertEqual(self._op(order).status, OneCOperation.STATUS_SKIPPED)
        self._dispatch(rounds=2)
        self.assertEqual(self.fake.calls, [])

    def test_8_late_payment_after_cancel_does_not_create(self):
        order = self._order(payment_type=Order.PAYMENT_ONLINE)
        with patch("apps.orders.tasks.enqueue_order_cancel"):
            self._request_cancel(order, execute=True)
        Order.objects.filter(pk=order.pk).update(payment_status=Order.PAYMENT_STATUS_PAID)
        from apps.orders.tasks import enqueue_order_sync

        with self.captureOnCommitCallbacks(execute=True):
            enqueue_order_sync(order.pk, paid=True)
        self._dispatch()
        reconcile_onec_orders()
        self._dispatch()
        self.assertEqual(self.fake.calls, [])
        self.assertFalse(OneCOperation.objects.filter(order=order).exists())

    def test_9_conflict_409_not_confirmed_and_not_retried(self):
        order = self._synced()
        next(iter(self.fake.documents.values()))["issued"] = True
        self._request_cancel(order, execute=True)
        order.refresh_from_db()
        self.assertFalse(order.is_cancelled())
        self.assertEqual(order.cancel_request_status, Order.CANCEL_REQUEST_REJECTED)
        self.assertEqual(self._reserved(), 2)
        self._dispatch(rounds=2)
        self.assertEqual(len(self.fake.calls_to("cancel")), 1)
        with self.assertRaises(OrderCancelError) as ctx:
            self._request_cancel(order)
        self.assertEqual(ctx.exception.code, "onec_cancel_rejected")

    def test_10_server_restart_during_cancel(self):
        order = self._synced()
        self.fake.fail("cancel", "crash")
        with self.captureOnCommitCallbacks(execute=False):
            self._request_cancel(order)
        op = self._op(order, OneCOperation.KIND_CANCEL_ORDER)
        stats = operations.dispatch_due_operations()
        self.assertEqual(stats["failed"], 1)
        OneCOperation.objects.filter(pk=op.pk).update(lease_until=timezone.now() - timedelta(seconds=1))
        stats = operations.dispatch_due_operations()
        self.assertEqual(stats["recovered"], 1)
        self._assert_cancelled_once(order)
        op.refresh_from_db()
        self.assertTrue(op.result["alreadyCancelled"])

    def test_legacy_snapshot_without_journal_attempts_is_cancelled_in_onec(self):
        """Заказ отправлен до журнала операций: снимок есть, у операции создания попыток нет."""
        order = self._synced()
        OneCOperation.objects.filter(order=order).update(attempts=0, request_payload={})
        self._request_cancel(order)
        order.refresh_from_db()
        self.assertEqual(order.cancel_request_status, Order.CANCEL_REQUEST_PENDING)
        self._dispatch()
        self._assert_cancelled_once(order)

    def test_paid_cancel_uses_original_paid(self):
        order = self._synced(payment_type=Order.PAYMENT_ONLINE, paid=True)
        self._request_cancel(order, execute=True, allow_paid=True)
        self.assertEqual(self.fake.calls_to("cancel")[0]["paid"], True)
        order.refresh_from_db()
        self.assertTrue(order.is_cancelled())

    def test_inbound_cancel_from_onec_skips_operations(self):
        order = self._order()
        self.fake.fail("orders", "timeout")
        self._schedule(order, paid=False)
        with self.captureOnCommitCallbacks(execute=True):
            cancel_order_and_release_stock(
                Order.objects.get(pk=order.pk), reason="onec", skip_onec_cancel=True, allow_paid=True
            )
        self.assertEqual(self._op(order).status, OneCOperation.STATUS_SKIPPED)
        self._dispatch(rounds=2)
        self.assertEqual(len(self.fake.calls_to("orders")), 1)
        self.assertEqual(self.fake.calls_to("cancel"), [])


class CancelApiTests(_Stage2Base):
    def test_customer_cancel_returns_202_until_confirmed(self):
        order = self._order()
        self._schedule(order, paid=False)
        api = APIClient()
        api.force_authenticate(user=self.user)
        with self.captureOnCommitCallbacks(execute=False):
            resp = api.post(f"/api/v1/orders/{order.id}/cancel/", {}, format="json")
        self.assertEqual(resp.status_code, 202, resp.content)
        self.assertEqual(resp.json()["cancel_request_status"], "pending")
        self.assertFalse(resp.json().get("can_cancel", False))
        self.assertEqual(resp.json()["code"], "cancel_pending")
        resp2 = api.post(f"/api/v1/orders/{order.id}/cancel/", {}, format="json")
        self.assertEqual(resp2.status_code, 202, resp2.content)
        self.assertEqual(resp2.json()["code"], "cancel_pending")
        self.assertEqual(resp2.json()["cancel_request_status"], "pending")
        self.assertFalse(Order.objects.get(pk=order.pk).is_cancelled())
        self.assertEqual(OneCOperation.objects.filter(order=order, kind=OneCOperation.KIND_CANCEL_ORDER).count(), 1)
        self._dispatch()
        detail = api.get(f"/api/v1/orders/{order.id}/")
        self.assertEqual(detail.json()["cancel_request_status"], "")

    def test_admin_delete_waits_for_onec(self):
        from django.contrib.auth.models import Group

        from apps.admin_api.permissions import RINGOO_GROUP_ORDERS

        order = self._order()
        self._schedule(order, paid=False)
        staff = User.objects.create_user(phone="79003990001", password="pass12345", is_staff=True)
        staff.groups.add(Group.objects.get_or_create(name=RINGOO_GROUP_ORDERS)[0])
        api = APIClient()
        api.force_authenticate(user=staff)
        resp = api.delete(f"/api/v1/admin/orders/{order.id}/")
        self.assertEqual(resp.status_code, 202, resp.content)
        self.assertEqual(resp.json()["code"], "cancel_pending")
        order.refresh_from_db()
        self.assertIsNone(order.admin_deleted_at)

    def test_status_transition_blocked_while_cancel_pending(self):
        from apps.orders.services.transitions import OrderTransitionError, transition_order_status

        order = self._order()
        self._schedule(order, paid=False)
        self._request_cancel(order)
        with self.assertRaises(OrderTransitionError) as ctx:
            transition_order_status(Order.objects.get(pk=order.pk), Order.STATUS_PROCESSING)
        self.assertEqual(ctx.exception.code, "cancel_pending")


class ReconciliationScenarioTests(_Stage2Base):
    def setUp(self):
        super().setUp()
        since = (timezone.now() - timedelta(days=2)).isoformat()
        override = self.settings(ONE_C_RECONCILE_SINCE=since)
        override.enable()
        self.addCleanup(override.disable)

    def _age(self, order, hours=2):
        past = timezone.now() - timedelta(hours=hours)
        Order.objects.filter(pk=order.pk).update(created_at=past, updated_at=past)

    def test_1_exists_in_both_nothing_to_do(self):
        order = self._order()
        self._schedule(order, paid=False)
        self._age(order)
        calls = len(self.fake.calls)
        self.assertEqual(reconcile_onec_orders(), {"create_ops_created": 0, "cancel_ops_created": 0})
        self._dispatch()
        self.assertEqual(len(self.fake.calls), calls)

    def test_2_exists_only_in_ringoo_lost_event(self):
        order = self._order()
        self._age(order)
        self.assertEqual(reconcile_onec_orders()["create_ops_created"], 1)
        self._dispatch()
        order.refresh_from_db()
        self.assertEqual(order.onec_sync_status, Order.ONEC_SYNC_SYNCED)
        self.assertEqual(len(self.fake.documents), 1)

    def test_3_document_only_in_onec_after_lost_response_and_lost_journal(self):
        """Ответ потерян, а запись журнала отсутствует (событие до журнала): снимок есть только в заказе."""
        order = self._order()
        self.fake.fail("orders", "lost")
        self._schedule(order, paid=False)
        OneCOperation.objects.filter(order=order).delete()
        self._age(order)
        self.assertEqual(reconcile_onec_orders()["create_ops_created"], 1)
        self._dispatch()
        order.refresh_from_db()
        doc = next(iter(self.fake.documents.values()))
        self.assertEqual(order.onec_document_id, doc["documentId"])
        self.assertEqual(len(self.fake.documents), 1)

    def test_4_diverged_local_cancel_propagated(self):
        order = self._order()
        self._schedule(order, paid=False)
        Order.objects.filter(pk=order.pk).update(status=Order.STATUS_CLOSED, closure_result=Order.CLOSURE_CANCELLED)
        self._age(order)
        self.assertEqual(reconcile_onec_orders()["cancel_ops_created"], 1)
        self._dispatch()
        order.refresh_from_db()
        self.assertEqual(order.onec_sync_status, Order.ONEC_SYNC_CANCELLED)
        self.assertTrue(next(iter(self.fake.documents.values()))["cancelled"])

    def test_4b_different_document_id_needs_attention(self):
        order = self._order()
        self.fake.fail("orders", "lost")
        self._schedule(order, paid=False)
        Order.objects.filter(pk=order.pk).update(onec_document_id=str(uuid.uuid4()))
        self._dispatch()
        op = self._op(order)
        self.assertEqual(op.status, OneCOperation.STATUS_ATTENTION)
        self.assertEqual(op.last_error_code, "document_id_mismatch")

    def test_5_already_cancelled_everywhere(self):
        order = self._order()
        self._schedule(order, paid=False)
        self._request_cancel(order, execute=True)
        self._age(order)
        calls = len(self.fake.calls)
        self.assertEqual(reconcile_onec_orders(), {"create_ops_created": 0, "cancel_ops_created": 0})
        self._dispatch()
        self.assertEqual(len(self.fake.calls), calls)

    def test_6_repeated_reconcile_idempotent(self):
        orders = [self._order() for _ in range(3)]
        for order in orders:
            self._age(order)
        self.assertEqual(reconcile_onec_orders()["create_ops_created"], 3)
        for _ in range(3):
            self.assertEqual(reconcile_onec_orders()["create_ops_created"], 0)
        self._dispatch()
        self.assertEqual(len(self.fake.documents), 3)

    def test_7_after_restart_expired_leases_and_reconcile(self):
        order = self._order()
        self.fake.fail("orders", "crash")
        with self.captureOnCommitCallbacks(execute=False):
            schedule_order_sync(order, paid=False)
        operations.dispatch_due_operations()
        OneCOperation.objects.update(lease_until=timezone.now() - timedelta(seconds=1))
        self._age(order)
        self.assertEqual(reconcile_onec_orders()["create_ops_created"], 0)
        health = operations.operations_health()
        self.assertEqual(health["expired_leases"], 1)
        operations.dispatch_due_operations()
        self.assertEqual(operations.operations_health()["expired_leases"], 0)
        self.assertEqual(len(self.fake.documents), 1)
        self.assertEqual(self._op(order).status, OneCOperation.STATUS_SUCCEEDED)

    def test_8_parallel_workers_and_reconcile_lock(self):
        orders = [self._order() for _ in range(2)]
        with self.captureOnCommitCallbacks(execute=False):
            for order in orders:
                schedule_order_sync(order, paid=False)
        nested = []

        def other_worker(endpoint, body):
            if len(nested) < 2:
                nested.append(operations.dispatch_due_operations())

        self.fake.on_request = other_worker
        operations.dispatch_due_operations()
        self.fake.on_request = None
        # Параллельный воркер не регистрирует покупателя второй раз: второй заказ ждёт регистрацию.
        self.assertEqual(len(self.fake.calls_to("registrate")), 1)
        waiting = self._op(orders[1])
        self.assertEqual(waiting.last_error_code, "waiting_registration")
        self.assertEqual(waiting.attempts, 0)
        self._dispatch()
        self.assertEqual(len(self.fake.calls_to("orders")), 2)
        self.assertEqual(len(self.fake.calls_to("registrate")), 1)
        self.assertEqual(len(self.fake.documents), 2)

        from apps.orders.tasks import reconcile_onec_orders_task

        cache.add("onec:orders-reconcile", "1", timeout=60)
        self.assertEqual(reconcile_onec_orders_task.delay().get()["reason"], "locked")


class MonitoringTests(_Stage2Base):
    def test_health_and_alerts_reflect_problems(self):
        order = self._order()
        self.fake.fail("orders", ("json_error", 409, "Конфликт"))
        self._schedule(order, paid=False)
        health = operations.operations_health()
        self.assertEqual(health["needs_attention"], 1)
        self.assertEqual(health["conflicts_409"], 1)
        self.assertEqual(health["open"], 0)

        from apps.payments.management.commands.report_ops_alerts import _onec_operations_alerts
        from django.conf import settings

        alerts = _onec_operations_alerts(settings)
        self.assertEqual(alerts["onec_operations_needs_attention"], 1)
        self.assertFalse(alerts["onec_operations_open_too_old"])


def _inbound(order, *, status, result=None, event_id=None):
    from integrations.onec.inbound import process_inbound_order_event

    data = {"event_id": event_id or f"evt-{uuid.uuid4()}", "order_number": order.order_number, "status": status}
    if result:
        data["result"] = result
    return process_inbound_order_event(data)


class AuditFixesTests(_Stage2Base):
    """Исправления по итогам аудита этапа 2 (логика; блокировки PostgreSQL — test_onec_operations_postgres)."""

    def _synced_order(self):
        order = self._order()
        self._schedule(order, paid=False)
        self.assertEqual(self._op(order).status, OneCOperation.STATUS_SUCCEEDED)
        return order

    def _cancel_op(self, order):
        return self._op(order, OneCOperation.KIND_CANCEL_ORDER)

    # 2. Выдача во время ожидающей отмены

    def test_fulfillment_closes_pending_cancel_without_sending(self):
        order = self._synced_order()
        self._request_cancel(order)
        self.assertEqual(Order.objects.get(pk=order.pk).cancel_request_status, Order.CANCEL_REQUEST_PENDING)
        _inbound(order, status=Order.STATUS_CLOSED, result=Order.CLOSURE_COMPLETED)
        order.refresh_from_db()
        self.assertTrue(order.is_fulfilled())
        self.assertEqual(order.cancel_request_status, Order.CANCEL_REQUEST_NONE)
        op = self._cancel_op(order)
        self.assertEqual((op.status, op.last_error_code), (OneCOperation.STATUS_SKIPPED, "order_fulfilled"))
        self._dispatch(rounds=2)
        self.assertEqual(self.fake.calls_to("cancel"), [])
        self.assertEqual(self._reserved(), 0)
        # Повтор входящего события (новый event_id) — идемпотентно.
        _inbound(order, status=Order.STATUS_CLOSED, result=Order.CLOSURE_COMPLETED)
        order.refresh_from_db()
        self.assertTrue(order.is_fulfilled())

    def test_late_cancel_response_after_fulfillment_is_ignored(self):
        order = self._synced_order()
        self._request_cancel(order)

        def issue_in_store(endpoint, body):
            if endpoint == "cancel":
                self.fake.on_request = None
                _inbound(order, status=Order.STATUS_CLOSED, result=Order.CLOSURE_COMPLETED)

        self.fake.on_request = issue_in_store
        outcome = operations.process_operation(self._cancel_op(order).pk)
        self.assertEqual(outcome.get("reason"), "lease_lost")
        order.refresh_from_db()
        self.assertTrue(order.is_fulfilled())
        self.assertEqual(order.cancel_request_status, Order.CANCEL_REQUEST_NONE)
        op = self._cancel_op(order)
        self.assertEqual((op.status, op.last_error_code), (OneCOperation.STATUS_SKIPPED, "order_fulfilled"))
        self._dispatch(rounds=2)
        self.assertEqual(len(self.fake.calls_to("cancel")), 1)

    def test_cancel_operation_never_cancels_fulfilled_order(self):
        order = self._synced_order()
        self._request_cancel(order)
        # Выдача мимо FSM (например, ручная правка) — операция отмены всё равно не шлёт cancel.
        Order.objects.filter(pk=order.pk).update(status=Order.STATUS_CLOSED, closure_result=Order.CLOSURE_COMPLETED)
        self._dispatch()
        self.assertEqual(self.fake.calls_to("cancel"), [])
        order.refresh_from_db()
        self.assertTrue(order.is_fulfilled())
        self.assertEqual(order.cancel_request_status, Order.CANCEL_REQUEST_NONE)
        self.assertEqual(self._cancel_op(order).status, OneCOperation.STATUS_SKIPPED)

    # 4. Входящая отмена из 1С

    def test_inbound_cancel_sets_onec_cancelled_and_reconcile_skips(self):
        order = self._synced_order()
        _inbound(order, status=Order.STATUS_CLOSED, result=Order.CLOSURE_CANCELLED)
        order.refresh_from_db()
        self.assertTrue(order.is_cancelled())
        self.assertEqual(order.onec_sync_status, Order.ONEC_SYNC_CANCELLED)
        self.assertEqual(self._reserved(), 0)
        past = timezone.now() - timedelta(hours=2)
        Order.objects.filter(pk=order.pk).update(created_at=past, updated_at=past)
        with self.settings(ONE_C_RECONCILE_SINCE=(timezone.now() - timedelta(days=2)).isoformat()):
            self.assertEqual(reconcile_onec_orders()["cancel_ops_created"], 0)
        self.assertIsNone(operations.ensure_cancel_operation_for_cancelled_order(order.pk))
        self._dispatch()
        self.assertEqual(self.fake.calls_to("cancel"), [])

    def test_inbound_cancel_closes_pending_site_cancel(self):
        order = self._synced_order()
        self._request_cancel(order)
        _inbound(order, status=Order.STATUS_CLOSED, result=Order.CLOSURE_CANCELLED)
        order.refresh_from_db()
        self.assertTrue(order.is_cancelled())
        self.assertEqual(order.onec_sync_status, Order.ONEC_SYNC_CANCELLED)
        self.assertEqual(order.cancel_request_status, Order.CANCEL_REQUEST_NONE)
        self.assertEqual(self._cancel_op(order).status, OneCOperation.STATUS_SKIPPED)
        self._dispatch(rounds=2)
        self.assertEqual(self.fake.calls_to("cancel"), [])

    def test_repeated_inbound_cancel_for_locally_cancelled_order(self):
        order = self._synced_order()
        # Локальная отмена устаревшим путём: документ остался в 1С, операция отмены в очереди.
        Order.objects.filter(pk=order.pk).update(status=Order.STATUS_CLOSED, closure_result=Order.CLOSURE_CANCELLED)
        self.assertIsNotNone(operations.ensure_cancel_operation_for_cancelled_order(order.pk))
        _inbound(order, status=Order.STATUS_CLOSED, result=Order.CLOSURE_CANCELLED)
        order.refresh_from_db()
        self.assertEqual(order.onec_sync_status, Order.ONEC_SYNC_CANCELLED)
        self.assertEqual(self._cancel_op(order).status, OneCOperation.STATUS_SKIPPED)
        self._dispatch()
        self.assertEqual(self.fake.calls_to("cancel"), [])

    # 5. Внешняя отмена во время создания

    def test_late_create_response_after_external_cancel_is_ignored(self):
        order = self._order()

        def cancelled_in_onec(endpoint, body):
            if endpoint == "orders":
                self.fake.on_request = None
                _inbound(order, status=Order.STATUS_CLOSED, result=Order.CLOSURE_CANCELLED)

        self.fake.on_request = cancelled_in_onec
        with self.captureOnCommitCallbacks(execute=False):
            schedule_order_sync(Order.objects.get(pk=order.pk), paid=False)
        outcome = operations.process_operation(self._op(order).pk)
        self.assertEqual(outcome.get("reason"), "lease_lost")
        order.refresh_from_db()
        self.assertTrue(order.is_cancelled())
        self.assertEqual(order.onec_sync_status, Order.ONEC_SYNC_CANCELLED)
        self.assertEqual(order.onec_document_id or "", "")
        op = self._op(order)
        self.assertEqual((op.status, op.last_error_code), (OneCOperation.STATUS_SKIPPED, "cancelled_by_onec"))
        self._dispatch(rounds=2)
        self.assertEqual(len(self.fake.calls_to("orders")), 1)
        self.assertEqual(self.fake.calls_to("cancel"), [])

    # 3. Удаление пользователя

    def test_user_deletion_keeps_operation_history(self):
        from django.core.management import call_command

        register_user_in_onec(self.user)
        reg = OneCOperation.objects.get(user=self.user)
        self.assertEqual(reg.status, OneCOperation.STATUS_SUCCEEDED)
        partner_id = reg.result["partnerId"]
        past = timezone.now() - timedelta(days=400)
        User.objects.filter(pk=self.user.pk).update(is_active=False, updated_at=past)
        call_command("cleanup_deactivated_users", "--execute", "--min-days=365", verbosity=0)
        self.assertFalse(User.objects.filter(pk=self.user.pk).exists())
        reg.refresh_from_db()
        self.assertIsNone(reg.user_id)
        self.assertEqual(reg.result["partnerId"], partner_id)
        self.assertEqual(reg.business_key, operations.registration_key_for_user(self.user.pk))
        # Незавершённая операция удалённого пользователя: обработчик не падает и не шлёт registrate.
        OneCOperation.objects.filter(pk=reg.pk).update(status=OneCOperation.STATUS_PENDING, next_attempt_at=None)
        outcome = operations.process_operation(reg.pk)
        reg.refresh_from_db()
        self.assertEqual((reg.status, reg.last_error_code), (OneCOperation.STATUS_SKIPPED, "subject_deleted"))
        self.assertEqual(outcome.get("code"), "subject_deleted")
        self.assertEqual(len(self.fake.calls_to("registrate")), 1)

    # 6. Повторная отмена

    def test_repeat_cancel_after_rejection_returns_409(self):
        order = self._synced_order()
        self.fake.fail("cancel", ("json_error", 409, "Заказ выдан"))
        api = APIClient()
        api.force_authenticate(user=self.user)
        with self.captureOnCommitCallbacks(execute=True):
            api.post(f"/api/v1/orders/{order.id}/cancel/", {}, format="json")
        self._dispatch()
        self.assertEqual(Order.objects.get(pk=order.pk).cancel_request_status, Order.CANCEL_REQUEST_REJECTED)
        resp = api.post(f"/api/v1/orders/{order.id}/cancel/", {}, format="json")
        self.assertEqual(resp.status_code, 409, resp.content)
        self.assertEqual(resp.json()["code"], "cancel_rejected")
        self.assertEqual(len(self.fake.calls_to("cancel")), 1)

    # 7. Ручное закрытие операции отмены

    def test_mark_resolved_clears_rejected_cancel_request(self):
        from django.contrib.admin.sites import AdminSite
        from django.contrib.messages.storage.fallback import FallbackStorage
        from django.test import RequestFactory

        from apps.orders.admin import OneCOperationAdmin

        order = self._synced_order()
        self.fake.fail("cancel", ("json_error", 409, "Заказ выдан"))
        self._request_cancel(order, execute=True)
        self._dispatch()
        op = self._cancel_op(order)
        self.assertEqual(op.status, OneCOperation.STATUS_ATTENTION)
        self.assertEqual(Order.objects.get(pk=order.pk).cancel_request_status, Order.CANCEL_REQUEST_REJECTED)

        staff = User.objects.create_superuser(phone="79003990077", password="pass12345")
        request = RequestFactory().post("/admin/")
        request.user = staff
        request.session = {}
        request._messages = FallbackStorage(request)
        OneCOperationAdmin(OneCOperation, AdminSite()).action_mark_resolved(
            request, OneCOperation.objects.filter(pk=op.pk)
        )
        op.refresh_from_db()
        self.assertEqual((op.status, op.last_error_code), (OneCOperation.STATUS_SKIPPED, "manual_resolved"))
        order.refresh_from_db()
        self.assertEqual(order.cancel_request_status, Order.CANCEL_REQUEST_NONE)
        self.assertFalse(order.is_cancelled())
        # После ручного решения менеджер отменяет заказ на сайте — без повторного cancel в 1С.
        cancel_order_and_release_stock(Order.objects.get(pk=order.pk), reason="staff", allow_paid=True)
        self.assertTrue(Order.objects.get(pk=order.pk).is_cancelled())
        self.assertEqual(len(self.fake.calls_to("cancel")), 1)

    # 8. Предохранитель

    def test_breaker_ignores_dependency_waits(self):
        waiting = [self._order() for _ in range(4)]
        self.fake.fail("orders", *(["timeout"] * 4))
        for order in waiting:
            self._schedule(order, paid=False)
            self.assertEqual(self._op(order).status, OneCOperation.STATUS_UNCERTAIN)
            self._request_cancel(order)
        OneCOperation.objects.filter(kind=OneCOperation.KIND_CANCEL_ORDER).update(
            next_attempt_at=timezone.now() - timedelta(minutes=1)
        )
        fresh = self._order()
        with self.captureOnCommitCallbacks(execute=False):
            schedule_order_sync(Order.objects.get(pk=fresh.pk), paid=False)
        stats = operations.dispatch_due_operations()
        self.assertNotIn("breaker_open", stats)
        self.assertEqual(stats["waiting"], 4)
        self.assertEqual(self._op(fresh).status, OneCOperation.STATUS_SUCCEEDED)
        for order in waiting:
            self.assertEqual(self._cancel_op(order).last_error_code, "waiting_create")

    def test_breaker_opens_on_real_onec_failures(self):
        orders = [self._order() for _ in range(4)]
        with self.captureOnCommitCallbacks(execute=False):
            for order in orders:
                schedule_order_sync(Order.objects.get(pk=order.pk), paid=False)
        register_user_in_onec(self.user)
        self.fake.fail("orders", 503, 503, 503)
        stats = operations.dispatch_due_operations()
        self.assertTrue(stats.get("breaker_open"))
        self.assertEqual(len(self.fake.calls_to("orders")), 3)
