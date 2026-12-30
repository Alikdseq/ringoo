"""
Блок 1: две цены — серийный cash=base / non-cash=base×1.20;
несерийный — одна цена; сервер считает итог заказа.
"""

from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from apps.orders.models import Order
from apps.orders.serializers import OrderCreateSerializer
from apps.products.models import Category, Product
from apps.products.pricing import (
    cash_price,
    non_cash_price,
    unit_price_for_payment,
)
from apps.stores.models import Stock, Store
from integrations.onec.orders import build_order_items_payload


class DualPricingUnitTests(TestCase):
    def test_serial_table_cases(self):
        cases = [
            ("100000", "100000.00", "120000.00"),
            ("50000", "50000.00", "60000.00"),
            ("1000", "1000.00", "1200.00"),
            ("999", "999.00", "1198.80"),
        ]
        for base, cash, non_cash in cases:
            with self.subTest(base=base):
                self.assertEqual(cash_price(base, is_serial=True), Decimal(cash))
                self.assertEqual(non_cash_price(base, is_serial=True), Decimal(non_cash))

    def test_non_serial_no_markup(self):
        base = Decimal("10000")
        self.assertEqual(cash_price(base, is_serial=False), Decimal("10000.00"))
        self.assertEqual(non_cash_price(base, is_serial=False), Decimal("10000.00"))
        self.assertEqual(
            unit_price_for_payment(base, "cash", is_serial=False), Decimal("10000.00")
        )
        self.assertEqual(
            unit_price_for_payment(base, "online", is_serial=False), Decimal("10000.00")
        )
        self.assertEqual(
            unit_price_for_payment(base, "card_on_delivery", is_serial=False),
            Decimal("10000.00"),
        )

    def test_payment_mapping_serial(self):
        base = Decimal("100000")
        self.assertEqual(
            unit_price_for_payment(base, "cash", is_serial=True), Decimal("100000.00")
        )
        self.assertEqual(
            unit_price_for_payment(base, "card_on_delivery", is_serial=True),
            Decimal("120000.00"),
        )
        self.assertEqual(
            unit_price_for_payment(base, "online", is_serial=True), Decimal("120000.00")
        )
        self.assertEqual(
            unit_price_for_payment(base, "bank_transfer", is_serial=True),
            Decimal("120000.00"),
        )
        # неизвестный → безнал (безопаснее) для серийных
        self.assertEqual(
            unit_price_for_payment(base, "weird", is_serial=True), Decimal("120000.00")
        )

    def test_no_double_markup(self):
        once = non_cash_price(Decimal("100"), is_serial=True)
        self.assertEqual(non_cash_price(Decimal("100"), is_serial=True), once)
        self.assertEqual(once, Decimal("120.00"))


class DualPricingOrderCreateTests(TestCase):
    def setUp(self):
        self.cat = Category.objects.create(title="C", slug="dual-c")
        self.p_a = Product.objects.create(
            title="A",
            slug="dual-a",
            price=Decimal("100000.00"),
            category=self.cat,
            is_active=True,
            is_serial=True,
        )
        self.p_b = Product.objects.create(
            title="B",
            slug="dual-b",
            price=Decimal("50000.00"),
            category=self.cat,
            is_active=True,
            is_serial=True,
        )
        self.p_acc = Product.objects.create(
            title="Acc",
            slug="dual-acc",
            price=Decimal("10000.00"),
            category=self.cat,
            is_active=True,
            is_serial=False,
        )
        self.store = Store.objects.create(name="S", slug="dual-s", address="a", city="c")
        Stock.objects.create(product=self.p_a, store=self.store, quantity=5, reserved_quantity=0)
        Stock.objects.create(product=self.p_b, store=self.store, quantity=5, reserved_quantity=0)
        Stock.objects.create(
            product=self.p_acc, store=self.store, quantity=5, reserved_quantity=0
        )

    def _payload(self, payment_type, *, client_total="1.00", items=None):
        return {
            "full_name": "Тест",
            "phone": "79001112233",
            "email": "buyer@example.com",
            "delivery_type": Order.DELIVERY_PICKUP,
            "store": str(self.store.id),
            "payment_type": payment_type,
            "items": items
            or [
                {"product_id": str(self.p_a.id), "quantity": 1},
                {"product_id": str(self.p_b.id), "quantity": 1},
            ],
            "total_amount": client_total,
            "consent_personal_data": True,
            "consent_offer": True,
        }

    def test_cash_total(self):
        ser = OrderCreateSerializer(data=self._payload("cash"))
        self.assertTrue(ser.is_valid(), ser.errors)
        self.assertEqual(ser.validated_data["total_amount"], Decimal("150000.00"))
        prices = sorted(r["price"] for r in ser.validated_data["items"])
        self.assertEqual(prices, [Decimal("50000.00"), Decimal("100000.00")])

    def test_card_on_delivery_total(self):
        ser = OrderCreateSerializer(data=self._payload("card_on_delivery"))
        self.assertTrue(ser.is_valid(), ser.errors)
        self.assertEqual(ser.validated_data["total_amount"], Decimal("180000.00"))

    def test_online_total(self):
        ser = OrderCreateSerializer(data=self._payload("online"))
        self.assertTrue(ser.is_valid(), ser.errors)
        self.assertEqual(ser.validated_data["total_amount"], Decimal("180000.00"))

    def test_client_cannot_underpay(self):
        ser = OrderCreateSerializer(data=self._payload("online", client_total="2.00"))
        self.assertTrue(ser.is_valid(), ser.errors)
        self.assertEqual(ser.validated_data["total_amount"], Decimal("180000.00"))

    def test_qty_recalc(self):
        data = self._payload("cash")
        data["items"] = [{"product_id": str(self.p_a.id), "quantity": 2}]
        ser = OrderCreateSerializer(data=data)
        self.assertTrue(ser.is_valid(), ser.errors)
        self.assertEqual(ser.validated_data["total_amount"], Decimal("200000.00"))

        data["payment_type"] = "card_on_delivery"
        ser2 = OrderCreateSerializer(data=data)
        self.assertTrue(ser2.is_valid(), ser2.errors)
        self.assertEqual(ser2.validated_data["total_amount"], Decimal("240000.00"))

    def test_non_serial_same_price_cash_and_online(self):
        items = [{"product_id": str(self.p_acc.id), "quantity": 2}]
        cash = OrderCreateSerializer(data=self._payload("cash", items=items))
        self.assertTrue(cash.is_valid(), cash.errors)
        self.assertEqual(cash.validated_data["total_amount"], Decimal("20000.00"))

        online = OrderCreateSerializer(data=self._payload("online", items=items))
        self.assertTrue(online.is_valid(), online.errors)
        self.assertEqual(online.validated_data["total_amount"], Decimal("20000.00"))

    def test_mixed_cart_serial_and_non_serial(self):
        items = [
            {"product_id": str(self.p_a.id), "quantity": 1},  # serial 100000 / 120000
            {"product_id": str(self.p_acc.id), "quantity": 1},  # non-serial 10000
        ]
        cash = OrderCreateSerializer(data=self._payload("cash", items=items))
        self.assertTrue(cash.is_valid(), cash.errors)
        self.assertEqual(cash.validated_data["total_amount"], Decimal("110000.00"))

        online = OrderCreateSerializer(data=self._payload("online", items=items))
        self.assertTrue(online.is_valid(), online.errors)
        self.assertEqual(online.validated_data["total_amount"], Decimal("130000.00"))


class DualPricingOneCPayloadTests(TestCase):
    """В 1С уходит amount из OrderItem.item_total (уже с учётом payment_type)."""

    def test_onec_amount_matches_paid_total(self):
        from apps.orders.models import OrderItem
        from tests.order_fsm_assertions import fsm_v2_create_kwargs

        cat = Category.objects.create(title="C2", slug="dual-c2")
        product = Product.objects.create(
            title="P",
            slug="dual-p2",
            price=Decimal("100000.00"),
            category=cat,
            is_active=True,
            is_serial=True,
            onec_code="00-DUAL-1",
        )
        store = Store.objects.create(
            name="S2",
            slug="dual-s2",
            address="a",
            city="c",
            onec_warehouse_id="12121212-1212-4212-8212-121212121212",
        )
        order = Order.objects.create(
            **fsm_v2_create_kwargs(
                full_name="T",
                phone="79001112233",
                delivery_type=Order.DELIVERY_PICKUP,
                store=store,
                payment_type=Order.PAYMENT_CARD_ON_DELIVERY,
                status=Order.STATUS_NEW,
                total_amount=Decimal("120000.00"),
                delivery_cost=Decimal("0"),
                consent_personal_data=True,
            )
        )
        OrderItem.objects.create(
            order=order,
            product=product,
            product_title=product.title,
            quantity=1,
            price=Decimal("120000.00"),
            item_total=Decimal("120000.00"),
            onec_product_code="00-DUAL-1",
            # Инструкция 1С: у строки обязателен sourceWarehouseId (склад резерва).
            source_store=store,
        )
        payload_items = build_order_items_payload(order)
        self.assertEqual(len(payload_items), 1)
        self.assertEqual(payload_items[0]["amount"], 120000.0)
        self.assertEqual(payload_items[0]["quantity"], 1)


class DualPricingAPIFieldsTests(TestCase):
    def test_list_exposes_dual_prices_for_serial(self):
        cat = Category.objects.create(title="C3", slug="dual-c3")
        Product.objects.create(
            title="P3",
            slug="dual-p3",
            price=Decimal("1000.00"),
            category=cat,
            is_active=True,
            is_serial=True,
        )
        client = APIClient()
        from django.urls import reverse

        url = reverse("api_v1:products:product-list")
        response = client.get(url)
        self.assertEqual(response.status_code, 200)
        row = response.json()["results"][0]
        self.assertEqual(row["price"], "1000.00")
        self.assertEqual(row["cash_price"], "1000.00")
        self.assertEqual(row["non_cash_price"], "1200.00")
        self.assertTrue(row["is_serial"])

    def test_list_exposes_single_price_for_non_serial(self):
        cat = Category.objects.create(title="C4", slug="dual-c4")
        Product.objects.create(
            title="P4",
            slug="dual-p4",
            price=Decimal("1000.00"),
            category=cat,
            is_active=True,
            is_serial=False,
        )
        client = APIClient()
        from django.urls import reverse

        url = reverse("api_v1:products:product-list")
        response = client.get(url)
        self.assertEqual(response.status_code, 200)
        row = response.json()["results"][0]
        self.assertEqual(row["cash_price"], "1000.00")
        self.assertEqual(row["non_cash_price"], "1000.00")
        self.assertFalse(row["is_serial"])
