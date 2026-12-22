"""Цвет ↔ 1С: productCode — код строки заказа; расхождение с кодом цвета блокирует отправку."""

from decimal import Decimal

from django.test import TestCase

from apps.orders.models import Order, OrderItem
from apps.products.models import Category, Product, ProductColor
from apps.stores.models import Store
from integrations.onec.orders import ITEM_KEYS, OneCOrderSyncBlocked, build_order_items_payload

WH = "13131313-1313-4313-8313-131313131313"


class ColorOnecMappingTests(TestCase):
    def setUp(self):
        cat = Category.objects.create(title="C", slug="c-map")
        self.product = Product.objects.create(
            title="P",
            slug="p-map",
            price=Decimal("10"),
            category=cat,
            onec_code="PROD-1",
        )
        self.color = ProductColor.objects.create(
            product=self.product,
            slug="black",
            label="Black",
            onec_code="PROD-1-BLACK",
            mapping_status=ProductColor.MAPPING_MATCHED,
        )
        store = Store.objects.create(
            name="S", slug="s-map", address="a", city="Москва", is_active=True, onec_warehouse_id=WH
        )
        self.order = Order.objects.create(
            order_number="ORD-MAP-1",
            full_name="A",
            phone="+79001112233",
            delivery_type=Order.DELIVERY_PICKUP,
            payment_type=Order.PAYMENT_CASH,
            status=Order.STATUS_NEW,
            store=store,
            total_amount=Decimal("10"),
        )
        OrderItem.objects.create(
            order=self.order,
            product=self.product,
            product_title="P",
            quantity=1,
            price=Decimal("10"),
            item_total=Decimal("10"),
            color=self.color,
            color_label="Black",
            color_slug="black",
            onec_product_code="PROD-1",
            onec_series_id="",
            source_store=store,
        )

    def test_matched_color_with_different_code_blocks(self):
        """
        Инструкция 1С: не подменять код товара кодом цвета; при противоречии данных
        сайта — блокировать отправку с диагностикой (ранее подставлялся код цвета).
        """
        with self.assertRaises(OneCOrderSyncBlocked) as ctx:
            build_order_items_payload(self.order)
        self.assertIn("PROD-1-BLACK", str(ctx.exception))

    def test_matched_color_with_same_code_uses_item_code(self):
        self.color.onec_code = "PROD-1"
        self.color.save()
        payload = build_order_items_payload(self.order)
        self.assertEqual(payload[0]["productCode"], "PROD-1")
        self.assertIsNone(payload[0]["seriesId"])
        self.assertNotIn("colorLabel", payload[0])

    def test_unmatched_uses_item_code(self):
        self.color.mapping_status = ProductColor.MAPPING_UNMATCHED
        self.color.save()
        payload = build_order_items_payload(self.order)
        self.assertEqual(payload[0]["productCode"], "PROD-1")
        self.assertEqual(set(payload[0]), set(ITEM_KEYS))
