"""
Двухценовая схема: cash = base, non-cash = base × 1.20.
Сервер пересчитывает итог по payment_type; клиентская цена игнорируется.
"""

from __future__ import annotations

from decimal import Decimal

from django.test import TestCase

from apps.orders.models import Order
from apps.orders.serializers import OrderCreateSerializer
from apps.products.models import Category, Product
from apps.products.pricing import (
    cash_price,
    non_cash_price,
    unit_price_for_payment,
)
from apps.stores.models import Stock, Store


class PricingHelpersTests(TestCase):
    def test_examples_from_spec(self):
        self.assertEqual(cash_price("100000"), Decimal("100000.00"))
        self.assertEqual(non_cash_price("100000"), Decimal("120000.00"))
        self.assertEqual(cash_price("50000"), Decimal("50000.00"))
        self.assertEqual(non_cash_price("50000"), Decimal("60000.00"))
        self.assertEqual(cash_price("25990"), Decimal("25990.00"))
        self.assertEqual(non_cash_price("25990"), Decimal("31188.00"))

    def test_idempotent_from_base_not_from_marked_up(self):
        base = Decimal("100000.00")
        once = unit_price_for_payment(base, "online")
        twice = unit_price_for_payment(once, "online")
        # повтор от уже увеличенной цены дал бы 144000 — убеждаемся, что хелпер
        # вызывается от base на уровне заказа; сам хелпер всегда ×1.20 от входа.
        self.assertEqual(once, Decimal("120000.00"))
        self.assertEqual(twice, Decimal("144000.00"))

    def test_payment_routing(self):
        base = Decimal("1000.00")
        self.assertEqual(unit_price_for_payment(base, "cash"), Decimal("1000.00"))
        self.assertEqual(unit_price_for_payment(base, "card_on_delivery"), Decimal("1200.00"))
        self.assertEqual(unit_price_for_payment(base, "online"), Decimal("1200.00"))
        self.assertEqual(unit_price_for_payment(base, "bank_transfer"), Decimal("1200.00"))


class OrderCreateDualPricingTests(TestCase):
    def setUp(self):
        self.cat = Category.objects.create(title="C", slug="dual-c")
        self.product = Product.objects.create(
            title="P",
            slug="dual-p",
            price=Decimal("100000.00"),
            category=self.cat,
            is_active=True,
        )
        self.store = Store.objects.create(name="S", slug="dual-s", address="a", city="c")
        Stock.objects.create(product=self.product, store=self.store, quantity=5, reserved_quantity=0)

    def _payload(self, payment_type: str, expected: str | None = None):
        data = {
            "full_name": "Тест",
            "phone": "79001112233",
            "delivery_type": Order.DELIVERY_PICKUP,
            "store": str(self.store.id),
            "payment_type": payment_type,
            "items": [
                {
                    "product_id": str(self.product.id),
                    "quantity": 1,
                    "expected_unit_price": expected,
                }
            ],
            "total_amount": "1.00",
            "delivery_cost": "999.00",
            "consent_personal_data": True,
        }
        return data

    def test_cash_uses_base(self):
        ser = OrderCreateSerializer(data=self._payload("cash", "100000.00"))
        self.assertTrue(ser.is_valid(), ser.errors)
        self.assertEqual(ser.validated_data["total_amount"], Decimal("100000.00"))
        self.assertEqual(ser.validated_data["items"][0]["price"], Decimal("100000.00"))

    def test_card_on_delivery_markup(self):
        ser = OrderCreateSerializer(data=self._payload("card_on_delivery", "120000.00"))
        self.assertTrue(ser.is_valid(), ser.errors)
        self.assertEqual(ser.validated_data["total_amount"], Decimal("120000.00"))
        self.assertEqual(ser.validated_data["items"][0]["price"], Decimal("120000.00"))

    def test_online_markup(self):
        ser = OrderCreateSerializer(data=self._payload("online", "120000.00"))
        self.assertTrue(ser.is_valid(), ser.errors)
        self.assertEqual(ser.validated_data["total_amount"], Decimal("120000.00"))

    def test_switch_cash_to_non_cash_from_same_base(self):
        cash = OrderCreateSerializer(data=self._payload("cash", "100000.00"))
        self.assertTrue(cash.is_valid(), cash.errors)
        card = OrderCreateSerializer(data=self._payload("card_on_delivery", "120000.00"))
        self.assertTrue(card.is_valid(), card.errors)
        self.assertEqual(cash.validated_data["total_amount"], Decimal("100000.00"))
        self.assertEqual(card.validated_data["total_amount"], Decimal("120000.00"))

    def test_client_cannot_force_cash_price_on_online(self):
        """Подмена expected/total: сервер всё равно ставит ×1.20 для online."""
        ser = OrderCreateSerializer(
            data=self._payload("online", "100000.00") | {"accept_price_changes": True}
        )
        # expected не совпал → без accept будет price_changed; с accept — итог серверный
        self.assertTrue(ser.is_valid(), ser.errors)
        self.assertEqual(ser.validated_data["total_amount"], Decimal("120000.00"))

    def test_price_changed_when_expected_wrong(self):
        ser = OrderCreateSerializer(data=self._payload("cash", "999.00"))
        self.assertFalse(ser.is_valid())
        self.assertIn("price_changed", str(ser.errors))

    def test_multi_qty_and_products(self):
        p2 = Product.objects.create(
            title="P2",
            slug="dual-p2",
            price=Decimal("25990.00"),
            category=self.cat,
            is_active=True,
        )
        Stock.objects.create(product=p2, store=self.store, quantity=5, reserved_quantity=0)
        data = self._payload("online", "120000.00")
        data["items"] = [
            {"product_id": str(self.product.id), "quantity": 2, "expected_unit_price": "120000.00"},
            {"product_id": str(p2.id), "quantity": 1, "expected_unit_price": "31188.00"},
        ]
        ser = OrderCreateSerializer(data=data)
        self.assertTrue(ser.is_valid(), ser.errors)
        # 2*120000 + 31188 = 271188
        self.assertEqual(ser.validated_data["total_amount"], Decimal("271188.00"))
