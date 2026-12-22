"""
Payload SiteOrders/orders по инструкции 1С (Ringoo_1C_API_v2).

Ранее reserveAllocations/sourceWarehouseId включались флагом и payload содержал
pickupStore/contractVersion. По инструкции: ровно поля orderId, orderNumber,
orderDate, warehouseId, ClientId, paid, items, reserveAllocations; у строки —
orderItemId, productCode, quantity, amount, seriesId, sourceWarehouseId.
"""

from __future__ import annotations

import copy
from datetime import datetime, timezone as dt_timezone
from decimal import Decimal

from django.test import TestCase

from apps.orders.models import Order, OrderItem
from apps.products.models import Category, Product
from apps.stores.models import Store
from integrations.onec.orders import (
    ITEM_KEYS,
    ORDER_KEYS,
    OneCOrderSyncBlocked,
    build_order_payload,
    build_reserve_allocations,
    format_onec_order_date,
    resolve_warehouse_id,
    validate_order_payload,
    validate_reserve_allocations_payload,
)

WH_VAT = "11111111-1111-4111-8111-111111111111"
WH_TECH = "22222222-2222-4222-8222-222222222222"
WH_OTHER = "33333333-3333-4333-8333-333333333333"
CLIENT = "44444444-4444-4444-8444-444444444444"
SERIES = "55555555-5555-4555-8555-555555555555"

# Пример из инструкции 1С (раздел «Создание заказа»).
DOC_EXAMPLE = {
    "orderId": "site-20261219-101",
    "orderNumber": "ORD-20261219-101",
    "orderDate": "2026-12-19T16:30:01+03:00",
    "warehouseId": "11111111-1111-4111-8111-111111111111",
    "ClientId": "44444444-4444-4444-8444-444444444444",
    "paid": True,
    "items": [
        {
            "orderItemId": "L1",
            "productCode": "00-00000031",
            "quantity": 2,
            "amount": 4000,
            "seriesId": None,
            "sourceWarehouseId": "11111111-1111-4111-8111-111111111111",
        },
        {
            "orderItemId": "L2",
            "productCode": "00-00032079",
            "quantity": 1,
            "amount": 59990,
            "seriesId": "33333333-3333-4333-8333-333333333333",
            "sourceWarehouseId": "22222222-2222-4222-8222-222222222222",
        },
    ],
    "reserveAllocations": [
        {
            "orderItemIds": ["L1"],
            "productCode": "00-00000031",
            "reservedQuantity": 2,
            "seriesId": None,
            "sourceWarehouseId": "11111111-1111-4111-8111-111111111111",
        },
        {
            "orderItemIds": ["L2"],
            "productCode": "00-00032079",
            "reservedQuantity": 1,
            "seriesId": "33333333-3333-4333-8333-333333333333",
            "sourceWarehouseId": "22222222-2222-4222-8222-222222222222",
        },
    ],
}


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


class DocExampleValidationTests(TestCase):
    def test_doc_example_is_valid(self):
        validate_order_payload(copy.deepcopy(DOC_EXAMPLE))

    def test_extra_fields_rejected(self):
        for extra in ("pickupStore", "contractVersion", "colorLabel"):
            payload = copy.deepcopy(DOC_EXAMPLE)
            payload[extra] = "x"
            with self.assertRaises(OneCOrderSyncBlocked, msg=extra):
                validate_order_payload(payload)
        payload = copy.deepcopy(DOC_EXAMPLE)
        payload["items"][0]["colorSlug"] = "black"
        with self.assertRaises(OneCOrderSyncBlocked):
            validate_order_payload(payload)

    def test_order_date_format_strict(self):
        for bad in ("2026-12-19T16:30:01.123+03:00", "2026-12-19T13:30:01Z", "2026-12-19 16:30:01"):
            payload = copy.deepcopy(DOC_EXAMPLE)
            payload["orderDate"] = bad
            with self.assertRaises(OneCOrderSyncBlocked, msg=bad):
                validate_order_payload(payload)

    def test_paid_must_be_bool(self):
        payload = copy.deepcopy(DOC_EXAMPLE)
        payload["paid"] = "true"
        with self.assertRaises(OneCOrderSyncBlocked):
            validate_order_payload(payload)

    def test_bad_uuids_rejected(self):
        for path in ("warehouseId", "ClientId"):
            payload = copy.deepcopy(DOC_EXAMPLE)
            payload[path] = "not-a-uuid"
            with self.assertRaises(OneCOrderSyncBlocked, msg=path):
                validate_order_payload(payload)
        payload = copy.deepcopy(DOC_EXAMPLE)
        payload["items"][1]["seriesId"] = "IMEI-123"
        payload["reserveAllocations"][1]["seriesId"] = "IMEI-123"
        with self.assertRaises(OneCOrderSyncBlocked):
            validate_order_payload(payload)

    def test_quantity_and_amount_bounds(self):
        cases = [
            ("quantity", 0),
            ("quantity", 1000000),
            ("quantity", 1.2345),
            ("amount", -1),
            ("amount", 1000000000),
            ("amount", 10.123),
        ]
        for key, value in cases:
            payload = copy.deepcopy(DOC_EXAMPLE)
            payload["items"][0][key] = value
            if key == "quantity":
                payload["reserveAllocations"][0]["reservedQuantity"] = value
            with self.assertRaises(OneCOrderSyncBlocked, msg=f"{key}={value}"):
                validate_order_payload(payload)

    def test_series_row_must_have_quantity_one(self):
        payload = copy.deepcopy(DOC_EXAMPLE)
        payload["items"][1]["quantity"] = 2
        payload["reserveAllocations"][1]["reservedQuantity"] = 2
        with self.assertRaises(OneCOrderSyncBlocked):
            validate_order_payload(payload)

    def test_items_count_limits(self):
        payload = copy.deepcopy(DOC_EXAMPLE)
        payload["items"] = []
        payload["reserveAllocations"] = []
        with self.assertRaises(OneCOrderSyncBlocked):
            validate_order_payload(payload)

        row = DOC_EXAMPLE["items"][0]

        def _rows(n):
            return [{**row, "orderItemId": f"L{i}"} for i in range(n)]

        payload = copy.deepcopy(DOC_EXAMPLE)
        payload["items"] = _rows(500)
        payload["reserveAllocations"] = build_reserve_allocations(payload["items"])
        validate_order_payload(payload)
        payload["items"] = _rows(501)
        payload["reserveAllocations"] = build_reserve_allocations(payload["items"])
        with self.assertRaises(OneCOrderSyncBlocked):
            validate_order_payload(payload)

    def test_allocation_sum_mismatch(self):
        payload = copy.deepcopy(DOC_EXAMPLE)
        payload["reserveAllocations"][0]["reservedQuantity"] = 1
        with self.assertRaises(OneCOrderSyncBlocked):
            validate_reserve_allocations_payload(payload)

    def test_allocation_row_twice_or_missing(self):
        payload = copy.deepcopy(DOC_EXAMPLE)
        payload["reserveAllocations"][1]["orderItemIds"] = ["L2", "L1"]
        with self.assertRaises(OneCOrderSyncBlocked):
            validate_reserve_allocations_payload(payload)
        payload = copy.deepcopy(DOC_EXAMPLE)
        payload["reserveAllocations"] = payload["reserveAllocations"][:1]
        with self.assertRaises(OneCOrderSyncBlocked):
            validate_reserve_allocations_payload(payload)

    def test_allocation_group_must_match_rows(self):
        for key, value in (("productCode", "00-00000032"), ("sourceWarehouseId", WH_OTHER), ("seriesId", SERIES)):
            payload = copy.deepcopy(DOC_EXAMPLE)
            payload["reserveAllocations"][0][key] = value
            with self.assertRaises(OneCOrderSyncBlocked, msg=key):
                validate_reserve_allocations_payload(payload)

    def test_build_allocations_groups_rows(self):
        rows = [
            {**DOC_EXAMPLE["items"][0], "orderItemId": "A", "quantity": 1.5},
            {**DOC_EXAMPLE["items"][0], "orderItemId": "B", "quantity": 2},
            DOC_EXAMPLE["items"][1],
        ]
        groups = build_reserve_allocations(rows)
        self.assertEqual(len(groups), 2)
        self.assertEqual(groups[0]["orderItemIds"], ["A", "B"])
        self.assertEqual(groups[0]["reservedQuantity"], 3.5)
        self.assertEqual(groups[1]["orderItemIds"], ["L2"])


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

    def test_exact_contract_shape(self):
        order = self._order_split()
        payload = build_order_payload(order, paid=False, client_id=CLIENT, warehouse_id=resolve_warehouse_id(order))
        self.assertEqual(list(payload.keys()), list(ORDER_KEYS))
        self.assertEqual(payload["warehouseId"], WH_VAT)
        self.assertIs(payload["paid"], False)
        for row in payload["items"]:
            self.assertEqual(list(row.keys()), list(ITEM_KEYS))
        self.assertRegex(payload["orderDate"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+03:00$")

    def test_order_date_moscow_without_ms(self):
        value = datetime(2026, 12, 19, 13, 30, 1, 987654, tzinfo=dt_timezone.utc)
        self.assertEqual(format_onec_order_date(value), "2026-12-19T16:30:01+03:00")

    def test_full_local_only(self):
        order = self._order_split(local_qty=5, tech_qty=0)
        payload = build_order_payload(order, paid=False, client_id=CLIENT, warehouse_id=WH_VAT)
        self.assertEqual(len(payload["items"]), 1)
        self.assertEqual(payload["items"][0]["sourceWarehouseId"], WH_VAT)
        self.assertEqual(payload["items"][0]["quantity"], 5)
        self.assertEqual(payload["items"][0]["amount"], 5000)
        self.assertEqual(len(payload["reserveAllocations"]), 1)
        self.assertEqual(payload["reserveAllocations"][0]["reservedQuantity"], 5)

    def test_split_3_plus_2(self):
        order = self._order_split(local_qty=3, tech_qty=2)
        payload = build_order_payload(order, paid=False, client_id=CLIENT, warehouse_id=WH_VAT)
        # Верхний warehouseId — магазин выдачи, не склад-источник.
        self.assertEqual(payload["warehouseId"], WH_VAT)
        by_src = {r["sourceWarehouseId"]: r["quantity"] for r in payload["items"]}
        self.assertEqual(by_src, {WH_VAT: 3, WH_TECH: 2})
        alloc = {a["sourceWarehouseId"]: a["reservedQuantity"] for a in payload["reserveAllocations"]}
        self.assertEqual(alloc, {WH_VAT: 3, WH_TECH: 2})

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
        for qty, src in ((3, other), (4, self.vat)):
            OrderItem.objects.create(
                order=order,
                product=p2,
                product_title=p2.title,
                quantity=qty,
                price=Decimal("500.00"),
                item_total=Decimal("500.00") * qty,
                onec_product_code=p2.onec_code,
                source_store=src,
            )
        payload = build_order_payload(order, paid=False, client_id=CLIENT, warehouse_id=WH_VAT)
        phone_qty = sum(r["quantity"] for r in payload["items"] if r["productCode"] == "00-ALLOC-1")
        case_qty = sum(r["quantity"] for r in payload["items"] if r["productCode"] == "00-ALLOC-2")
        self.assertEqual(phone_qty, 3)
        self.assertEqual(case_qty, 7)
        self.assertEqual(len(payload["reserveAllocations"]), 4)

    def test_product_code_kept_verbatim(self):
        order = self._order_split(local_qty=1, tech_qty=0)
        order.items.update(onec_product_code="00-00000031")
        payload = build_order_payload(order, paid=False, client_id=CLIENT, warehouse_id=WH_VAT)
        self.assertEqual(payload["items"][0]["productCode"], "00-00000031")

    def test_missing_source_warehouse_blocked(self):
        order = self._order_split(local_qty=1, tech_qty=0)
        self.vat.onec_warehouse_id = ""
        self.vat.save(update_fields=["onec_warehouse_id"])
        with self.assertRaises(OneCOrderSyncBlocked):
            build_order_payload(order, paid=False, client_id=CLIENT, warehouse_id=WH_VAT)

    def test_missing_source_store_blocked(self):
        order = self._order_split(local_qty=1, tech_qty=0)
        order.items.update(source_store=None)
        with self.assertRaises(OneCOrderSyncBlocked):
            build_order_payload(order, paid=False, client_id=CLIENT, warehouse_id=WH_VAT)
