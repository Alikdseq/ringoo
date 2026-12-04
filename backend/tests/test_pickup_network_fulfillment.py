"""
Самовывоз: точка получения может обеспечиваться сетью розницы
(+ tech-sklad только для Ватутина). Остатки источников не смешиваются.
"""

from __future__ import annotations

from decimal import Decimal

from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from apps.orders.models import Order
from apps.products.models import Category, Product
from apps.stores.models import Stock, Store
from integrations.onec.orders import (
    INTERNAL_WAREHOUSE_SLUG,
    InsufficientStockAtStore,
    can_fulfill_pickup_quantity,
    plan_and_reserve_for_pickup,
)


def _mk():
    cat = Category.objects.create(title="C", slug=f"net-c-{Category.objects.count()}")
    phone = Product.objects.create(
        title="Phone",
        slug=f"net-phone-{Product.objects.count()}",
        price=Decimal("1000.00"),
        category=cat,
        is_active=True,
        is_serial=False,
    )
    headphones = Product.objects.create(
        title="Headphones",
        slug=f"net-hp-{Product.objects.count()}",
        price=Decimal("500.00"),
        category=cat,
        is_active=True,
        is_serial=False,
    )
    vlad = Store.objects.create(
        name="Владикавказская",
        slug=f"vlad-{Store.objects.count()}",
        city="Владикавказ",
        address="ул. Владикавказская",
        is_active=True,
        is_warehouse=False,
    )
    beslan = Store.objects.create(
        name="Беслан, Сигова",
        slug=f"beslan-{Store.objects.count()}",
        city="Беслан",
        address="ул. Сигова",
        is_active=True,
        is_warehouse=False,
    )
    vatutina = Store.objects.create(
        name="Ватутина",
        slug="vatutina-33",
        city="Владикавказ",
        address="ул. Ватутина, 33",
        is_active=True,
        is_warehouse=False,
    )
    tech = Store.objects.create(
        name="Склад",
        slug=INTERNAL_WAREHOUSE_SLUG,
        city="Владикавказ",
        address="склад",
        is_active=True,
        is_warehouse=True,
    )
    return phone, headphones, vlad, beslan, vatutina, tech


def _stock(product, store, qty):
    return Stock.objects.create(
        product=product,
        store=store,
        quantity=qty,
        reserved_quantity=0,
        onec_series_id="",
    )


def _order_payload(store, items):
    total = sum(Decimal(str(it["price"])) * it["quantity"] for it in items)
    return {
        "from_cart": False,
        "full_name": "Тест Покупатель",
        "phone": "+79001234567",
        "email": None,
        "delivery_type": "pickup",
        "delivery_address": {},
        "store": str(store.id),
        "payment_type": "cash",
        "items": [
            {"product_id": str(it["product"].id), "quantity": it["quantity"]}
            for it in items
        ],
        "total_amount": str(total),
        "delivery_cost": "0",
        "bonus_used": "0",
        "consent_personal_data": True,
        "consent_offer": True,
        "consent_marketing": False,
    }


@override_settings(
    CACHES={
        "default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"},
        "sessions": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"},
    },
    CELERY_TASK_ALWAYS_EAGER=True,
)
class PickupNetworkFulfillmentTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        (
            self.phone,
            self.headphones,
            self.vlad,
            self.beslan,
            self.vatutina,
            self.tech,
        ) = _mk()

    def test_two_stores_both_pickups_selectable(self):
        """Телефон только во Владикавказской, наушники только в Беслане → обе точки OK."""
        _stock(self.phone, self.vlad, 1)
        _stock(self.headphones, self.beslan, 2)

        self.assertTrue(
            can_fulfill_pickup_quantity(
                product_id=self.phone.pk, quantity=1, pickup_store=self.vlad
            )
        )
        self.assertTrue(
            can_fulfill_pickup_quantity(
                product_id=self.headphones.pk, quantity=2, pickup_store=self.vlad
            )
        )
        self.assertTrue(
            can_fulfill_pickup_quantity(
                product_id=self.phone.pk, quantity=1, pickup_store=self.beslan
            )
        )

        resp = self.client.post(
            "/api/v1/orders/",
            _order_payload(
                self.vlad,
                [
                    {"product": self.phone, "quantity": 1, "price": "1000.00"},
                    {"product": self.headphones, "quantity": 2, "price": "500.00"},
                ],
            ),
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        order = Order.objects.get(pk=resp.json()["id"])
        self.assertEqual(order.store_id, self.vlad.id)
        self.assertEqual(order.transfer_state, Order.TRANSFER_AWAITING_ARRIVAL)
        by_product_source = {
            (str(i.product_id), str(i.source_store_id)): i.quantity
            for i in order.items.all()
        }
        self.assertEqual(by_product_source[(str(self.phone.id), str(self.vlad.id))], 1)
        self.assertEqual(
            by_product_source[(str(self.headphones.id), str(self.beslan.id))], 2
        )

    def test_vatutina_and_vlad_split_cart(self):
        _stock(self.phone, self.vatutina, 1)
        _stock(self.headphones, self.vlad, 1)

        for pickup in (self.vatutina, self.vlad):
            self.assertTrue(
                can_fulfill_pickup_quantity(
                    product_id=self.phone.pk, quantity=1, pickup_store=pickup
                )
            )
            self.assertTrue(
                can_fulfill_pickup_quantity(
                    product_id=self.headphones.pk, quantity=1, pickup_store=pickup
                )
            )

        resp = self.client.post(
            "/api/v1/orders/",
            _order_payload(
                self.vlad,
                [
                    {"product": self.phone, "quantity": 1, "price": "1000.00"},
                    {"product": self.headphones, "quantity": 1, "price": "500.00"},
                ],
            ),
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        order = Order.objects.get(pk=resp.json()["id"])
        self.assertEqual(order.store_id, self.vlad.id)
        sources = {str(i.source_store_id) for i in order.items.all()}
        self.assertEqual(sources, {str(self.vlad.id), str(self.vatutina.id)})

    def test_warehouse_only_item_allows_vatutina_not_other_retail(self):
        """Склад → только Ватутина; произвольный retail без локального остатка — нет."""
        _stock(self.phone, self.vlad, 2)
        _stock(self.headphones, self.tech, 2)

        self.assertTrue(
            can_fulfill_pickup_quantity(
                product_id=self.headphones.pk, quantity=2, pickup_store=self.vatutina
            )
        )
        self.assertFalse(
            can_fulfill_pickup_quantity(
                product_id=self.headphones.pk, quantity=2, pickup_store=self.vlad
            )
        )

        blocked = self.client.post(
            "/api/v1/orders/",
            _order_payload(
                self.vlad,
                [
                    {"product": self.phone, "quantity": 1, "price": "1000.00"},
                    {"product": self.headphones, "quantity": 2, "price": "500.00"},
                ],
            ),
            format="json",
        )
        self.assertEqual(blocked.status_code, 400)

        ok = self.client.post(
            "/api/v1/orders/",
            _order_payload(
                self.vatutina,
                [
                    {"product": self.phone, "quantity": 1, "price": "1000.00"},
                    {"product": self.headphones, "quantity": 2, "price": "500.00"},
                ],
            ),
            format="json",
        )
        self.assertEqual(ok.status_code, 201, ok.content)
        order = Order.objects.get(pk=ok.json()["id"])
        self.assertEqual(order.store_id, self.vatutina.id)
        by_source = {
            (str(i.product_id), str(i.source_store_id)): i.quantity
            for i in order.items.all()
        }
        self.assertEqual(by_source[(str(self.phone.id), str(self.vlad.id))], 1)
        self.assertEqual(by_source[(str(self.headphones.id), str(self.tech.id))], 2)

    def test_other_store_still_cannot_pull_warehouse_alone(self):
        _stock(self.phone, self.tech, 3)
        with self.assertRaises(InsufficientStockAtStore):
            plan_and_reserve_for_pickup(
                product=self.phone,
                quantity=1,
                price=Decimal("1000.00"),
                pickup_store=self.vlad,
            )

    def test_split_qty_across_retail_sources(self):
        _stock(self.phone, self.vlad, 3)
        _stock(self.phone, self.beslan, 2)
        lines, needs = plan_and_reserve_for_pickup(
            product=self.phone,
            quantity=5,
            price=Decimal("1000.00"),
            pickup_store=self.vatutina,
        )
        self.assertTrue(needs)
        self.assertEqual(sum(l["quantity"] for l in lines), 5)
        sources = {str(l["source_store_id"]) for l in lines}
        self.assertEqual(sources, {str(self.vlad.id), str(self.beslan.id)})
        self.assertNotIn(str(self.tech.id), sources)

    def test_product_detail_exposes_warehouse_separately(self):
        _stock(self.phone, self.vlad, 2)
        _stock(self.phone, self.tech, 5)
        resp = self.client.get(f"/api/v1/products/products/{self.phone.slug}/")
        self.assertEqual(resp.status_code, 200, resp.content)
        body = resp.json()
        self.assertEqual(body.get("internal_warehouse_available"), 5)
        store_ids = {str(r["store"]) for r in body.get("stock") or []}
        self.assertIn(str(self.vlad.id), store_ids)
        self.assertNotIn(str(self.tech.id), store_ids)
        self.assertEqual(body.get("availability_status"), "in_stock")

    def test_warehouse_only_product_is_in_stock_on_detail(self):
        _stock(self.headphones, self.tech, 4)
        resp = self.client.get(f"/api/v1/products/products/{self.headphones.slug}/")
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body.get("internal_warehouse_available"), 4)
        self.assertEqual(body.get("stock") or [], [])
        self.assertEqual(body.get("availability_status"), "in_stock")

    def test_vatutina_local_then_other_retail_remainder(self):
        """Часть qty локально на Ватутина, остаток — из другого retail (не со склада)."""
        _stock(self.phone, self.vatutina, 2)
        _stock(self.phone, self.vlad, 3)
        lines, needs = plan_and_reserve_for_pickup(
            product=self.phone,
            quantity=4,
            price=Decimal("1000.00"),
            pickup_store=self.vatutina,
        )
        self.assertTrue(needs)
        by_source = {}
        for line in lines:
            sid = str(line["source_store_id"])
            by_source[sid] = by_source.get(sid, 0) + int(line["quantity"])
        self.assertEqual(by_source[str(self.vatutina.id)], 2)
        self.assertEqual(by_source[str(self.vlad.id)], 2)
        self.assertNotIn(str(self.tech.id), by_source)

    def test_insufficient_network_qty_rejected(self):
        _stock(self.phone, self.vlad, 1)
        _stock(self.phone, self.beslan, 1)
        with self.assertRaises(InsufficientStockAtStore):
            plan_and_reserve_for_pickup(
                product=self.phone,
                quantity=5,
                price=Decimal("1000.00"),
                pickup_store=self.vatutina,
            )

    def test_delivery_cannot_use_warehouse_or_other_retail(self):
        """Доставка комплектуется только локально в выбранном магазине."""
        _stock(self.phone, self.tech, 5)
        _stock(self.phone, self.vlad, 2)
        payload = _order_payload(
            self.vatutina,
            [{"product": self.phone, "quantity": 1, "price": "1000.00"}],
        )
        payload["delivery_type"] = "delivery"
        payload["delivery_address"] = {
            "city": "Владикавказ",
            "street": "Тестовая",
            "house": "1",
        }
        resp = self.client.post("/api/v1/orders/", payload, format="json")
        self.assertEqual(resp.status_code, 400)

    def test_single_retail_store_can_be_pickup_for_itself(self):
        _stock(self.phone, self.vlad, 1)
        self.assertTrue(
            can_fulfill_pickup_quantity(
                product_id=self.phone.pk, quantity=1, pickup_store=self.vlad
            )
        )
        # Retail↔retail: другие точки тоже могут быть точкой получения.
        self.assertTrue(
            can_fulfill_pickup_quantity(
                product_id=self.phone.pk, quantity=1, pickup_store=self.beslan
            )
        )
        resp = self.client.post(
            "/api/v1/orders/",
            _order_payload(
                self.vlad,
                [{"product": self.phone, "quantity": 1, "price": "1000.00"}],
            ),
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        order = Order.objects.get(pk=resp.json()["id"])
        self.assertEqual(order.store_id, self.vlad.id)
        self.assertEqual(order.transfer_state, Order.TRANSFER_NONE)
        self.assertEqual(order.items.get().source_store_id, self.vlad.id)
