"""
Stage 5 hardening: Django Admin transfer_state, confirm-arrival guards, returns restock.
"""

from __future__ import annotations

from decimal import Decimal

from django.contrib.admin.sites import AdminSite
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import RequestFactory, TestCase, override_settings
from rest_framework.test import APIClient

from apps.admin_api.permissions import RINGOO_GROUP_ORDERS
from apps.orders.admin import OrderAdmin
from apps.orders.models import Order, OrderItem
from apps.orders.services import (
    TransferConfirmError,
    cancel_order_and_release_stock,
    confirm_order_transfer_arrival,
)
from apps.orders.services.transitions import OrderTransitionError, transition_order_status
from apps.products.models import Category, Product
from apps.returns.models import ReturnItem, ReturnRequest
from apps.returns.services import create_return_request, inspect_and_maybe_restock, transition_return
from apps.stores.models import Stock, Store
from apps.users.admin_mfa import issue_tokens_with_admin_mfa
from integrations.onec.orders import INTERNAL_WAREHOUSE_SLUG

User = get_user_model()


def _mk_transfer_order(*, transfer_state=Order.TRANSFER_AWAITING_ARRIVAL, status=Order.STATUS_PROCESSING):
    cat = Category.objects.create(title="C", slug=f"h5-c-{Category.objects.count()}")
    product = Product.objects.create(
        title="P",
        slug=f"h5-p-{Product.objects.count()}",
        price=Decimal("1000.00"),
        category=cat,
        is_active=True,
    )
    n = Store.objects.count()
    vatutina = Store.objects.create(
        name="Ватутина",
        slug=f"h5-vat-{n}",
        city="c",
        address="a",
        is_active=True,
        is_warehouse=False,
    )
    tech = Store.objects.create(
        name="Склад",
        slug=f"h5-tech-{n}",
        city="c",
        address="wh",
        is_active=True,
        is_warehouse=True,
    )
    order = Order.objects.create(
        full_name="A",
        phone="79001112233",
        delivery_type=Order.DELIVERY_PICKUP,
        store=vatutina,
        payment_type=Order.PAYMENT_CASH,
        status=status,
        total_amount=Decimal("1000.00"),
        consent_personal_data=True,
        transfer_state=transfer_state,
    )
    OrderItem.objects.create(
        order=order,
        product=product,
        product_title=product.title,
        quantity=1,
        price=Decimal("1000.00"),
        item_total=Decimal("1000.00"),
        source_store=tech,
    )
    return order, product, vatutina, tech


class DjangoAdminTransferStateTests(TestCase):
    def setUp(self):
        self.staff = User.objects.create_superuser(
            phone="79009991111", email="adm@example.com", password="x"
        )
        self.factory = RequestFactory()
        self.admin = OrderAdmin(Order, AdminSite())

    def test_transfer_state_is_readonly(self):
        self.assertIn("transfer_state", self.admin.readonly_fields)
        self.assertIn("transfer_arrived_at", self.admin.readonly_fields)

    def test_save_model_ignores_forged_transfer_state(self):
        order, _, _, _ = _mk_transfer_order()
        req = self.factory.post("/")
        req.user = self.staff
        from django.contrib.messages.storage.fallback import FallbackStorage

        setattr(req, "session", {})
        setattr(req, "_messages", FallbackStorage(req))

        order.transfer_state = Order.TRANSFER_ARRIVED  # forged in-memory
        order.full_name = "Updated Name"
        self.admin.save_model(req, order, form=None, change=True)
        order.refresh_from_db()
        self.assertEqual(order.transfer_state, Order.TRANSFER_AWAITING_ARRIVAL)
        self.assertEqual(order.full_name, "Updated Name")

    def test_ready_still_blocked_while_awaiting(self):
        order, _, _, _ = _mk_transfer_order()
        with self.assertRaises(OrderTransitionError) as ctx:
            transition_order_status(order, Order.STATUS_READY, reason="admin_try")
        self.assertEqual(ctx.exception.code, "transfer_awaiting_arrival")
        order.refresh_from_db()
        self.assertEqual(order.status, Order.STATUS_PROCESSING)
        self.assertEqual(order.transfer_state, Order.TRANSFER_AWAITING_ARRIVAL)


class ConfirmArrivalGuardTests(TestCase):
    def test_rejects_none_transfer(self):
        order, _, _, _ = _mk_transfer_order(transfer_state=Order.TRANSFER_NONE)
        with self.assertRaises(TransferConfirmError) as ctx:
            confirm_order_transfer_arrival(order)
        self.assertEqual(ctx.exception.code, "transfer_not_required")

    def test_rejects_cancelled(self):
        order, _, _, _ = _mk_transfer_order()
        cancel_order_and_release_stock(order, reason="t")
        with self.assertRaises(TransferConfirmError) as ctx:
            confirm_order_transfer_arrival(order)
        self.assertEqual(ctx.exception.code, "order_terminal")

    def test_rejects_closed_completed(self):
        order, _, _, _ = _mk_transfer_order(status=Order.STATUS_PROCESSING)
        # Confirm first so FSM allows ready→closed path without transfer block after we force closed
        order.transfer_state = Order.TRANSFER_ARRIVED
        order.save(update_fields=["transfer_state"])
        transition_order_status(order, Order.STATUS_READY, reason="t")
        transition_order_status(
            order,
            Order.STATUS_CLOSED,
            closure_result=Order.CLOSURE_COMPLETED,
            reason="t",
        )
        order.transfer_state = Order.TRANSFER_AWAITING_ARRIVAL
        order.save(update_fields=["transfer_state"])
        with self.assertRaises(TransferConfirmError) as ctx:
            confirm_order_transfer_arrival(order)
        self.assertEqual(ctx.exception.code, "order_terminal")

    def test_idempotent_arrived(self):
        order, _, _, _ = _mk_transfer_order()
        a = confirm_order_transfer_arrival(order)
        b = confirm_order_transfer_arrival(order)
        self.assertEqual(a.transfer_state, Order.TRANSFER_ARRIVED)
        self.assertEqual(b.transfer_arrived_at, a.transfer_arrived_at)


@override_settings(ADMIN_OTP_ENABLED=False, RETURNS_ENABLED=False)
class ConfirmArrivalAdminApiTests(TestCase):
    def setUp(self):
        Group.objects.get_or_create(name=RINGOO_GROUP_ORDERS)
        self.staff = User.objects.create_user(
            phone="79009992222", password="pass12345", is_staff=True
        )
        self.staff.groups.add(Group.objects.get(name=RINGOO_GROUP_ORDERS))
        self.client = APIClient()
        access, _ = issue_tokens_with_admin_mfa(self.staff)
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {access}")

    def test_api_rejects_cancelled(self):
        order, _, _, _ = _mk_transfer_order()
        cancel_order_and_release_stock(order, reason="t")
        resp = self.client.post(f"/api/v1/admin/orders/{order.id}/confirm-arrival/")
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()["code"], "order_terminal")
        order.refresh_from_db()
        self.assertEqual(order.transfer_state, Order.TRANSFER_AWAITING_ARRIVAL)

    def test_api_rejects_no_transfer(self):
        order, _, _, _ = _mk_transfer_order(transfer_state=Order.TRANSFER_NONE)
        resp = self.client.post(f"/api/v1/admin/orders/{order.id}/confirm-arrival/")
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()["code"], "transfer_not_required")


class ReturnRestockExplicitStoreTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(phone="79003334455", password="pass")
        self.admin = User.objects.create_user(
            phone="79003334466", password="pass", is_staff=True, is_superuser=True
        )
        cat = Category.objects.create(title="C", slug="ret-h5-c")
        self.product = Product.objects.create(
            title="Phone", slug="ret-h5-p", price=Decimal("1000.00"), category=cat
        )
        self.vatutina = Store.objects.create(
            name="Vat", slug="ret-vat", address="a", city="c", is_active=True, is_warehouse=False
        )
        self.tech = Store.objects.create(
            name="Tech",
            slug="ret-tech",
            address="w",
            city="c",
            is_active=True,
            is_warehouse=True,
        )
        Stock.objects.create(product=self.product, store=self.vatutina, quantity=2)
        Stock.objects.create(product=self.product, store=self.tech, quantity=3)
        self.order = Order.objects.create(
            user=self.user,
            order_number="ORD-RET-H5",
            full_name="A",
            phone="79003334455",
            delivery_type=Order.DELIVERY_PICKUP,
            payment_type=Order.PAYMENT_CASH,
            status=Order.STATUS_CLOSED,
            closure_result=Order.CLOSURE_COMPLETED,
            store=self.vatutina,
            total_amount=Decimal("5000.00"),
        )
        self.oi_local = OrderItem.objects.create(
            order=self.order,
            product=self.product,
            product_title="Phone",
            quantity=2,
            price=Decimal("1000.00"),
            item_total=Decimal("2000.00"),
            source_store=self.vatutina,
        )
        self.oi_wh = OrderItem.objects.create(
            order=self.order,
            product=self.product,
            product_title="Phone",
            quantity=3,
            price=Decimal("1000.00"),
            item_total=Decimal("3000.00"),
            source_store=self.tech,
        )

    def _to_inspection(self, rr):
        for st in (
            ReturnRequest.STATUS_UNDER_REVIEW,
            ReturnRequest.STATUS_APPROVED,
            ReturnRequest.STATUS_AWAITING_SHIPMENT,
            ReturnRequest.STATUS_IN_TRANSIT,
            ReturnRequest.STATUS_RECEIVED,
            ReturnRequest.STATUS_INSPECTION,
        ):
            transition_return(rr, st, actor=self.admin)
            rr.refresh_from_db()

    def test_requires_explicit_store(self):
        rr = create_return_request(
            order=self.order,
            user=self.user,
            ground=ReturnRequest.GROUND_QUALITY_OK,
            demand=ReturnRequest.DEMAND_REFUND,
            description="x",
            items=[{"order_item_id": self.oi_local.pk, "quantity": 1}],
        )
        self._to_inspection(rr)
        item = rr.items.get()
        with self.assertRaises(ValueError):
            inspect_and_maybe_restock(
                rr,
                item_updates=[
                    {
                        "return_item_id": item.pk,
                        "condition": ReturnItem.CONDITION_SELLABLE,
                        "restock_qty": 1,
                    }
                ],
                actor=self.admin,
                store_id=None,
            )

    def test_restock_to_explicit_vatutina_not_auto_source(self):
        rr = create_return_request(
            order=self.order,
            user=self.user,
            ground=ReturnRequest.GROUND_QUALITY_OK,
            demand=ReturnRequest.DEMAND_REFUND,
            description="x",
            items=[{"order_item_id": self.oi_wh.pk, "quantity": 1}],
        )
        self._to_inspection(rr)
        item = rr.items.get()
        before_vat = Stock.objects.get(product=self.product, store=self.vatutina).quantity
        before_tech = Stock.objects.get(product=self.product, store=self.tech).quantity
        # Физически товар принят в Ватутина — явный store_id, не source_store=tech.
        inspect_and_maybe_restock(
            rr,
            item_updates=[
                {
                    "return_item_id": item.pk,
                    "condition": ReturnItem.CONDITION_SELLABLE,
                    "restock_qty": 1,
                    "store_id": self.vatutina.pk,
                }
            ],
            actor=self.admin,
        )
        self.assertEqual(
            Stock.objects.get(product=self.product, store=self.vatutina).quantity,
            before_vat + 1,
        )
        self.assertEqual(
            Stock.objects.get(product=self.product, store=self.tech).quantity,
            before_tech,
        )
        item.refresh_from_db()
        self.assertEqual(item.restock_store_id, self.vatutina.pk)

    def test_split_partial_and_over_qty(self):
        rr = create_return_request(
            order=self.order,
            user=self.user,
            ground=ReturnRequest.GROUND_QUALITY_OK,
            demand=ReturnRequest.DEMAND_REFUND,
            description="x",
            items=[
                {"order_item_id": self.oi_local.pk, "quantity": 1},
                {"order_item_id": self.oi_wh.pk, "quantity": 2},
            ],
        )
        self.assertEqual(rr.items.count(), 2)
        with self.assertRaises(ValueError):
            create_return_request(
                order=self.order,
                user=self.user,
                ground=ReturnRequest.GROUND_QUALITY_OK,
                demand=ReturnRequest.DEMAND_REFUND,
                description="over",
                items=[{"order_item_id": self.oi_local.pk, "quantity": 2}],
            )

    def test_restock_idempotent_key(self):
        rr = create_return_request(
            order=self.order,
            user=self.user,
            ground=ReturnRequest.GROUND_QUALITY_OK,
            demand=ReturnRequest.DEMAND_REFUND,
            description="x",
            items=[{"order_item_id": self.oi_local.pk, "quantity": 1}],
        )
        self._to_inspection(rr)
        item = rr.items.get()
        before = Stock.objects.get(product=self.product, store=self.vatutina).quantity
        payload = [
            {
                "return_item_id": item.pk,
                "condition": ReturnItem.CONDITION_SELLABLE,
                "restock_qty": 1,
                "store_id": self.vatutina.pk,
            }
        ]
        inspect_and_maybe_restock(rr, item_updates=payload, actor=self.admin)
        # Повтор с тем же ключом (restocked already 1 → remaining 0) — ошибка qty.
        with self.assertRaises(ValueError):
            inspect_and_maybe_restock(rr, item_updates=payload, actor=self.admin)
        self.assertEqual(
            Stock.objects.get(product=self.product, store=self.vatutina).quantity,
            before + 1,
        )
