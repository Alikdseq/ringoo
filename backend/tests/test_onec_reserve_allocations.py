"""
Распределение резервов в payload SiteOrders (feature flag).

По умолчанию флаг выкл. — старый формат без sourceWarehouseId.
При включении — pickupStore + per-item source + reserveAllocations.
"""

from __future__ import annotations

from decimal import Decimal

from django.test import TestCase, override_settings

from apps.orders.models import Order, OrderItem
from apps.products.models import Category, Product
from apps.stores.models import Stock, Store
from integrations.onec.orders import (
    RESERVE_ALLOCATIONS_CONTRACT_VERSION,
    OneCOrderSyncBlocked,
    build_order_payload,
    build_reserve_allocations,
    payload_for_paid_transition,
    resolve_warehouse_id,
    validate_reserve_allocations_payload,
)

WH_VAT = "11111111-1111-4111-8111-111111111111"
WH_TECH = "22222222-2222-4222-8222-222222222222"
WH_OTHER = "33333333-3333-4333-8333-333333333333"
CLIENT = "44444444-4444-4444-8444-444444444444"


def _stores():
    vat = Store.objects.create(
        name="Ватутина",
        slug="vatutina-33",
        city="c",
        address="a",
        is_active=True,
        is_warehouse=False,
        onec_warehouse_id=WH_VAT,
    )
    tech = Store.objects.create(
        name="Склад",
        slug="tech-sklad",
        city="c",
        address="w",
        is_active=True,
        is_warehouse=True,
        onec_warehouse_id=WH_TECH,
    )
    return vat, tech


class ReserveAllocationsPayloadTests(TestCase):
    def setUp(self):
        self.cat = Category.objects.create(title="C", slug="alloc-c")
        self.vat, self.tech = _stores()
        self.product = Product.objects.create(
            title="Phone",
            slug="alloc-phone",
            price=Decimal("1000.00"),
            category=self.cat,
            onec_code="00-ALLOC-1",
            is_active=True,
        )

    def _order_split(self, *, local_qty=3, tech_qty=2):
        order = Order.objects.create(
            full_name="Иванов Иван",
            phone="+79001112233",
            delivery_type=Order.DELIVERY_PICKUP,
            store=self.vat,
            payment_type=Order.PAYMENT_CASH,
            total_amount=Decimal("5000.00"),
            status=Order.STATUS_NEW,
            consent_personal_data=True,
            transfer_state=Order.TRANSFER_AWAITING_ARRIVAL,
        )
        if local_qty:
            OrderItem.objects.create(
                order=order,
                product=self.product,
                product_title=self.product.title,
                quantity=local_qty,
                price=Decimal("1000.00"),
                item_total=Decimal("1000.00") * local_qty,
                onec_product_code=self.product.onec_code,
                source_store=self.vat,
            )
        if tech_qty:
            OrderItem.objects.create(
                order=order,
                product=self.product,
                product_title=self.product.title,
                quantity=tech_qty,
                price=Decimal("1000.00"),
                item_total=Decimal("1000.00") * tech_qty,
                onec_product_code=self.product.onec_code,
                source_store=self.tech,
            )
        return order

    def test_flag_off_keeps_legacy_shape(self):
        order = self._order_split()
        payload = build_order_payload(
            order, paid=False, client_id=CLIENT, warehouse_id=resolve_warehouse_id(order)
        )
        self.assertEqual(payload["warehouseId"], WH_VAT)
        self.assertNotIn("pickupStore", payload)
        self.assertNotIn("reserveAllocations", payload)
        self.assertNotIn("contractVersion", payload)
        for row in payload["items"]:
            self.assertNotIn("sourceWarehouseId", row)
            self.assertNotIn("orderItemId", row)

    @override_settings(ONE_C_ORDER_RESERVE_ALLOCATIONS_ENABLED=True)
    def test_full_local_only(self):
        order = self._order_split(local_qty=5, tech_qty=0)
        payload = build_order_payload(
            order, paid=False, client_id=CLIENT, warehouse_id=WH_VAT
        )
        self.assertEqual(payload["contractVersion"], RESERVE_ALLOCATIONS_CONTRACT_VERSION)
        self.assertEqual(payload["warehouseId"], WH_VAT)
        self.assertEqual(payload["pickupStore"]["warehouseId"], WH_VAT)
        self.assertEqual(payload["pickupStore"]["storeSlug"], "vatutina-33")
        self.assertEqual(len(payload["items"]), 1)
        self.assertEqual(payload["items"][0]["sourceWarehouseId"], WH_VAT)
        self.assertEqual(payload["items"][0]["quantity"], 5)
        self.assertEqual(len(payload["reserveAllocations"]), 1)
        self.assertEqual(payload["reserveAllocations"][0]["reservedQuantity"], 5)
        self.assertEqual(payload["reserveAllocations"][0]["sourceWarehouseId"], WH_VAT)

    @override_settings(ONE_C_ORDER_RESERVE_ALLOCATIONS_ENABLED=True)
    def test_split_3_plus_2(self):
        order = self._order_split(local_qty=3, tech_qty=2)
        payload = build_order_payload(
            order, paid=False, client_id=CLIENT, warehouse_id=WH_VAT
        )
        # Верхний warehouseId — выдача, не tech.
        self.assertEqual(payload["warehouseId"], WH_VAT)
        self.assertNotEqual(payload["warehouseId"], WH_TECH)
        by_src = {r["sourceWarehouseId"]: r["quantity"] for r in payload["items"]}
        self.assertEqual(by_src[WH_VAT], 3)
        self.assertEqual(by_src[WH_TECH], 2)
        alloc = {
            a["sourceWarehouseId"]: a["reservedQuantity"] for a in payload["reserveAllocations"]
        }
        self.assertEqual(alloc[WH_VAT], 3)
        self.assertEqual(alloc[WH_TECH], 2)
        self.assertEqual(sum(alloc.values()), 5)

    @override_settings(ONE_C_ORDER_RESERVE_ALLOCATIONS_ENABLED=True)
    def test_multi_product_independent(self):
        order = self._order_split(local_qty=2, tech_qty=1)
        p2 = Product.objects.create(
            title="Case",
            slug="alloc-case",
            price=Decimal("500.00"),
            category=self.cat,
            onec_code="00-ALLOC-2",
            is_active=True,
        )
        other = Store.objects.create(
            name="Other",
            slug="other-store",
            city="c",
            address="o",
            is_active=True,
            onec_warehouse_id=WH_OTHER,
        )
        OrderItem.objects.create(
            order=order,
            product=p2,
            product_title=p2.title,
            quantity=3,
            price=Decimal("500.00"),
            item_total=Decimal("1500.00"),
            onec_product_code=p2.onec_code,
            source_store=other,
        )
        OrderItem.objects.create(
            order=order,
            product=p2,
            product_title=p2.title,
            quantity=4,
            price=Decimal("500.00"),
            item_total=Decimal("2000.00"),
            onec_product_code=p2.onec_code,
            source_store=self.vat,
        )
        payload = build_order_payload(
            order, paid=False, client_id=CLIENT, warehouse_id=WH_VAT
        )
        phone_qty = sum(
            r["quantity"] for r in payload["items"] if r["productCode"] == "00-ALLOC-1"
        )
        case_qty = sum(
            r["quantity"] for r in payload["items"] if r["productCode"] == "00-ALLOC-2"
        )
        self.assertEqual(phone_qty, 3)
        self.assertEqual(case_qty, 7)
        validate_reserve_allocations_payload(payload)

    @override_settings(ONE_C_ORDER_RESERVE_ALLOCATIONS_ENABLED=True)
    def test_missing_source_warehouse_blocked(self):
        order = self._order_split(local_qty=1, tech_qty=0)
        self.vat.onec_warehouse_id = ""
        self.vat.save(update_fields=["onec_warehouse_id"])
        with self.assertRaises(OneCOrderSyncBlocked):
            build_order_payload(order, paid=False, client_id=CLIENT, warehouse_id=WH_VAT)

    @override_settings(ONE_C_ORDER_RESERVE_ALLOCATIONS_ENABLED=True)
    def test_validate_rejects_sum_mismatch(self):
        payload = {
            "warehouseId": WH_VAT,
            "pickupStore": {"warehouseId": WH_VAT, "storeSlug": "vatutina-33"},
            "items": [
                {
                    "productCode": "X",
                    "quantity": 5,
                    "amount": 1,
                    "seriesId": None,
                    "orderItemId": "a",
                    "sourceWarehouseId": WH_VAT,
                }
            ],
            "reserveAllocations": [
                {
                    "productCode": "X",
                    "seriesId": None,
                    "sourceWarehouseId": WH_VAT,
                    "reservedQuantity": 4,
                    "orderItemIds": ["a"],
                }
            ],
        }
        with self.assertRaises(OneCOrderSyncBlocked):
            validate_reserve_allocations_payload(payload)

    @override_settings(ONE_C_ORDER_RESERVE_ALLOCATIONS_ENABLED=True)
    def test_validate_rejects_negative_and_missing_fields(self):
        with self.assertRaises(OneCOrderSyncBlocked):
            validate_reserve_allocations_payload(
                {
                    "warehouseId": WH_VAT,
                    "pickupStore": {"warehouseId": WH_VAT},
                    "items": [
                        {
                            "productCode": "X",
                            "quantity": 0,
                            "orderItemId": "a",
                            "sourceWarehouseId": WH_VAT,
                        }
                    ],
                    "reserveAllocations": [],
                }
            )

    @override_settings(ONE_C_ORDER_RESERVE_ALLOCATIONS_ENABLED=True)
    def test_paid_transition_preserves_allocations(self):
        order = self._order_split()
        first = build_order_payload(
            order, paid=False, client_id=CLIENT, warehouse_id=WH_VAT
        )
        snap = dict(first)
        snap.pop("paid", None)
        order.onec_payload_snapshot = snap
        order.save(update_fields=["onec_payload_snapshot"])
        again = payload_for_paid_transition(order, paid=True)
        self.assertTrue(again["paid"])
        self.assertEqual(again["reserveAllocations"], first["reserveAllocations"])
        self.assertEqual(again["pickupStore"], first["pickupStore"])
        self.assertEqual(again["items"], first["items"])

    @override_settings(ONE_C_ORDER_RESERVE_ALLOCATIONS_ENABLED=True)
    def test_build_allocations_helper(self):
        order = self._order_split(local_qty=3, tech_qty=2)
        rows = build_reserve_allocations(order)
        self.assertEqual(sum(r["reservedQuantity"] for r in rows), 5)
        self.assertEqual({r["sourceWarehouseId"] for r in rows}, {WH_VAT, WH_TECH})
