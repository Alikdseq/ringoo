"""
Географический приоритет источников самовывоза (apps/stores/data/pickup_source_priority.json).

Порядок: остаток точки выдачи → точки строго по очереди JSON (tech-sklad — на своей позиции).
С каждого источника берётся min(доступно, осталось). Нехватка → откат всего заказа.

PostgreSQL-часть (блокировки, параллельные заказы):
  set RINGOO_TEST_POSTGRES=1
  set DJANGO_SETTINGS_MODULE=config.settings.test_postgres
  python manage.py test tests.test_pickup_source_priority -v 2
"""

from __future__ import annotations

import io
import json
import os
import tempfile
import threading
import unittest
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection, connections, transaction
from django.test import SimpleTestCase, TestCase, TransactionTestCase, override_settings
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from apps.orders.models import Order, OrderItem
from apps.orders.services import cancel_order_and_release_stock
from apps.products.models import Category, Product
from apps.stores.models import Stock, StockMovement, Store
from apps.stores.pickup_priority import (
    DEFAULT_PATH,
    PickupPriorityConfigError,
    load_pickup_priority,
    parse_pickup_priority,
    pickup_source_slugs,
)
from integrations.onec.orders import (
    INTERNAL_WAREHOUSE_SLUG,
    InsufficientStockAtStore,
    build_order_payload,
    can_fulfill_pickup_quantity,
    plan_and_reserve_for_pickup,
    resolve_warehouse_id,
    validate_order_payload,
)
from integrations.onec.warehouse_map import CONFIRMED_WAREHOUSES

CONFIRMED = {w.suggested_slug: w for w in CONFIRMED_WAREHOUSES}
CLIENT_ID = "44444444-4444-4444-8444-444444444444"

EXPECTED_PRIORITY = {
    "ardon-sovetov-1": (
        "beslan-sigova-52",
        "vladikavkazskaya-35",
        "kosta-288",
        "kosta-199",
        "dovatora-5",
        "kirova-41",
        "vatutina-33",
        "tech-sklad",
    ),
    "beslan-sigova-52": (
        "vladikavkazskaya-35",
        "kosta-288",
        "ardon-sovetov-1",
        "kosta-199",
        "kirova-41",
        "tech-sklad",
        "vatutina-33",
        "dovatora-5",
    ),
    "vatutina-33": (
        "tech-sklad",
        "kirova-41",
        "kosta-199",
        "dovatora-5",
        "kosta-288",
        "vladikavkazskaya-35",
        "beslan-sigova-52",
        "ardon-sovetov-1",
    ),
    "vladikavkazskaya-35": (
        "kosta-288",
        "kosta-199",
        "kirova-41",
        "dovatora-5",
        "vatutina-33",
        "tech-sklad",
        "beslan-sigova-52",
        "ardon-sovetov-1",
    ),
    "dovatora-5": (
        "kosta-199",
        "vatutina-33",
        "kirova-41",
        "tech-sklad",
        "vladikavkazskaya-35",
        "kosta-288",
        "beslan-sigova-52",
        "ardon-sovetov-1",
    ),
    "kirova-41": (
        "tech-sklad",
        "vatutina-33",
        "kosta-199",
        "dovatora-5",
        "kosta-288",
        "vladikavkazskaya-35",
        "beslan-sigova-52",
        "ardon-sovetov-1",
    ),
    "kosta-199": (
        "kirova-41",
        "vatutina-33",
        "tech-sklad",
        "dovatora-5",
        "kosta-288",
        "vladikavkazskaya-35",
        "beslan-sigova-52",
        "ardon-sovetov-1",
    ),
    "kosta-288": (
        "vladikavkazskaya-35",
        "kosta-199",
        "kirova-41",
        "tech-sklad",
        "vatutina-33",
        "dovatora-5",
        "beslan-sigova-52",
        "ardon-sovetov-1",
    ),
}

LOCMEM = {
    "default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"},
    "sessions": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"},
}


def _network() -> dict[str, Store]:
    """Все 9 точек с реальными slug и подтверждёнными onec_warehouse_id (как в миграциях)."""
    stores = {}
    for w in CONFIRMED_WAREHOUSES:
        store, _ = Store.objects.update_or_create(
            slug=w.suggested_slug,
            defaults={
                "name": w.ringoo_label,
                "city": "Владикавказ",
                "address": w.ringoo_label,
                "is_active": True,
                "is_warehouse": w.is_warehouse,
                "onec_warehouse_id": w.warehouse_id,
            },
        )
        stores[w.suggested_slug] = store
    return stores


def _product(tag: str) -> Product:
    n = Product.objects.count()
    cat = Category.objects.create(title="C", slug=f"psp-c-{tag}-{n}")
    return Product.objects.create(
        title=f"Product {tag}",
        slug=f"psp-p-{tag}-{n}",
        price=Decimal("1000.00"),
        category=cat,
        onec_code=f"00-PSP-{tag}-{n}",
        is_active=True,
        is_serial=False,
    )


def _payload(store, items, *, delivery_type="pickup"):
    total = sum(Decimal("1000.00") * qty for _, qty in items)
    body = {
        "from_cart": False,
        "full_name": "Тест Покупатель",
        "phone": "+79001234567",
        "email": None,
        "delivery_type": delivery_type,
        "delivery_address": {},
        "store": str(store.id),
        "payment_type": "cash",
        "items": [{"product_id": str(p.id), "quantity": qty} for p, qty in items],
        "total_amount": str(total),
        "delivery_cost": "0",
        "bonus_used": "0",
        "consent_personal_data": True,
        "consent_offer": True,
        "consent_marketing": False,
    }
    if delivery_type == "delivery":
        body["delivery_address"] = {
            "city": "Владикавказ",
            "street": "Тестовая",
            "house": "1",
        }
    return body


def _write_config(directory: str, name: str, data) -> str:
    path = Path(directory) / name
    if isinstance(data, str):
        path.write_text(data, encoding="utf-8")
    else:
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return str(path)


def _valid_config(priority: dict[str, list[str]]) -> dict:
    return {
        "version": 3,
        "distance_method": "haversine_straight_line",
        "pickup_source_priority": priority,
    }


class PickupPriorityConfigTests(SimpleTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name

    def test_bundled_config_matches_specification(self):
        config = load_pickup_priority(DEFAULT_PATH)
        self.assertEqual(config.version, 3)
        self.assertEqual(config.distance_method, "haversine_straight_line")
        self.assertEqual(config.priority, EXPECTED_PRIORITY)
        self.assertEqual(list(config.priority), list(EXPECTED_PRIORITY))

    def test_bundled_slugs_are_confirmed_1c_warehouses(self):
        config = load_pickup_priority(DEFAULT_PATH)
        self.assertEqual(config.all_slugs, frozenset(CONFIRMED))
        warehouses = [slug for slug, w in CONFIRMED.items() if w.is_warehouse]
        self.assertEqual(warehouses, [INTERNAL_WAREHOUSE_SLUG])
        self.assertNotIn(INTERNAL_WAREHOUSE_SLUG, config.priority)

    def test_each_queue_has_all_other_points_once(self):
        config = load_pickup_priority(DEFAULT_PATH)
        for pickup, sources in config.priority.items():
            self.assertEqual(len(sources), len(set(sources)), pickup)
            self.assertNotIn(pickup, sources)
            self.assertEqual(set(sources), set(config.all_slugs) - {pickup}, pickup)

    def test_warehouse_position_is_taken_from_json(self):
        config = load_pickup_priority(DEFAULT_PATH)
        positions = {p: s.index(INTERNAL_WAREHOUSE_SLUG) for p, s in config.priority.items()}
        self.assertEqual(positions["vatutina-33"], 0)
        self.assertEqual(positions["kosta-288"], 3)
        self.assertEqual(positions["ardon-sovetov-1"], 7)

    def test_rejects_invalid_structures(self):
        good = {"a": ["b", "c"], "b": ["a", "c"]}
        cases = {
            "not_object": [],
            "version_2": {**_valid_config(good), "version": 2},
            "version_bool": {**_valid_config(good), "version": True},
            "no_method": {**_valid_config(good), "distance_method": ""},
            "empty_priority": _valid_config({}),
            "duplicate": _valid_config({"a": ["b", "b", "c"], "b": ["a", "c"]}),
            "self_in_queue": _valid_config({"a": ["a", "b", "c"], "b": ["a", "c"]}),
            "missing_point": _valid_config({"a": ["b", "c"], "b": ["a"]}),
            "empty_queue": _valid_config({"a": [], "b": ["a"]}),
            "not_list": _valid_config({"a": "b,c", "b": ["a", "c"]}),
            "blank_slug": _valid_config({"a": ["b", " "], "b": ["a", " "]}),
        }
        for name, data in cases.items():
            with self.subTest(name), self.assertRaises(PickupPriorityConfigError):
                parse_pickup_priority(data)
        parse_pickup_priority(_valid_config(good))

    def test_broken_json_file_rejected(self):
        path = _write_config(self.tmp, "broken.json", '{"version": 3, ')
        with self.assertRaises(PickupPriorityConfigError):
            load_pickup_priority(Path(path))

    def test_missing_file_rejected(self):
        with self.assertRaises(PickupPriorityConfigError):
            load_pickup_priority(Path(self.tmp) / "absent.json")

    def test_invalid_config_yields_no_sources(self):
        path = _write_config(self.tmp, "dup.json", _valid_config({"a": ["b", "b"], "b": ["a"]}))
        with override_settings(PICKUP_SOURCE_PRIORITY_FILE=path):
            with self.assertLogs("apps.stores.pickup_priority", "ERROR"):
                self.assertEqual(pickup_source_slugs("a"), ())

    def test_unconfigured_pickup_yields_no_sources(self):
        with self.assertLogs("apps.stores.pickup_priority", "WARNING"):
            self.assertEqual(pickup_source_slugs("unknown-store"), ())


@override_settings(CACHES=LOCMEM, CELERY_TASK_ALWAYS_EAGER=True)
class PickupPriorityReservationTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.s = _network()
        self.slug_by_id = {store.pk: slug for slug, store in self.s.items()}
        self.product = _product("A")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name

    def stock(self, slug, qty, *, reserved=0, product=None):
        return Stock.objects.create(
            product=product or self.product,
            store=self.s[slug],
            quantity=qty,
            reserved_quantity=reserved,
            onec_series_id="",
        )

    def reserved(self, product=None) -> dict[str, int]:
        rows = Stock.objects.filter(product=product or self.product, reserved_quantity__gt=0)
        out: dict[str, int] = {}
        for row in rows:
            slug = self.slug_by_id[row.store_id]
            out[slug] = out.get(slug, 0) + row.reserved_quantity
        return out

    def plan(self, pickup_slug, qty, product=None):
        lines, needs = plan_and_reserve_for_pickup(
            product=product or self.product,
            quantity=qty,
            price=Decimal("1000.00"),
            pickup_store=self.s[pickup_slug],
        )
        taken: dict[str, int] = {}
        for line in lines:
            slug = self.slug_by_id[line["source_store_id"]]
            taken[slug] = taken.get(slug, 0) + int(line["quantity"])
        return taken, needs

    def item_sources(self, order, product=None) -> dict[str, int]:
        out: dict[str, int] = {}
        for item in OrderItem.objects.filter(order=order, product=product or self.product):
            slug = self.slug_by_id[item.source_store_id]
            out[slug] = out.get(slug, 0) + item.quantity
        return out

    # 1
    def test_local_stock_sufficient_uses_only_pickup(self):
        self.stock("vatutina-33", 3)
        self.stock("tech-sklad", 5)
        self.stock("kirova-41", 5)
        taken, needs = self.plan("vatutina-33", 2)
        self.assertEqual(taken, {"vatutina-33": 2})
        self.assertFalse(needs)
        self.assertEqual(self.reserved(), {"vatutina-33": 2})

    # 2
    def test_first_source_in_json_order_is_used(self):
        self.stock("tech-sklad", 5)
        self.stock("vatutina-33", 5)
        taken, needs = self.plan("kirova-41", 2)
        self.assertEqual(taken, {"tech-sklad": 2})
        self.assertTrue(needs)
        self.assertEqual(self.reserved(), {"tech-sklad": 2})

        self.stock("kirova-41", 5)
        taken, _ = self.plan("kosta-199", 1)
        self.assertEqual(taken, {"kirova-41": 1})

    # 3
    def test_source_without_stock_is_skipped(self):
        self.stock("kosta-199", 2)
        taken, _ = self.plan("vatutina-33", 2)
        self.assertEqual(taken, {"kosta-199": 2})
        self.assertEqual(self.reserved(), {"kosta-199": 2})

    # 4
    def test_warehouse_used_at_its_json_position(self):
        # kosta-288: vladikavkazskaya-35, kosta-199, kirova-41, tech-sklad, vatutina-33, dovatora-5, …
        self.stock("kosta-199", 1)
        self.stock("tech-sklad", 5)
        self.stock("dovatora-5", 5)
        taken, _ = self.plan("kosta-288", 3)
        self.assertEqual(taken, {"kosta-199": 1, "tech-sklad": 2})
        self.assertEqual(self.reserved(), {"kosta-199": 1, "tech-sklad": 2})

        # ardon-sovetov-1: …, vatutina-33, tech-sklad — склад последний.
        other = _product("B")
        self.stock("tech-sklad", 5, product=other)
        self.stock("vatutina-33", 1, product=other)
        taken, _ = self.plan("ardon-sovetov-1", 2, product=other)
        self.assertEqual(taken, {"vatutina-33": 1, "tech-sklad": 1})
        self.assertEqual(self.reserved(other), {"vatutina-33": 1, "tech-sklad": 1})

    # 5
    def test_empty_warehouse_is_skipped(self):
        self.stock("tech-sklad", 0)
        self.stock("kirova-41", 1)
        taken, _ = self.plan("vatutina-33", 1)
        self.assertEqual(taken, {"kirova-41": 1})
        self.assertEqual(
            Stock.objects.get(product=self.product, store=self.s["tech-sklad"]).reserved_quantity,
            0,
        )

    # 6, 7, 8
    def test_partial_local_then_remainder_from_queue(self):
        self.stock("vatutina-33", 1)
        self.stock("tech-sklad", 3)
        self.stock("kirova-41", 2)
        self.stock("kosta-199", 5)
        taken, needs = self.plan("vatutina-33", 5)
        self.assertEqual(taken, {"vatutina-33": 1, "tech-sklad": 3, "kirova-41": 1})
        self.assertTrue(needs)
        self.assertEqual(self.reserved(), {"vatutina-33": 1, "tech-sklad": 3, "kirova-41": 1})

    # 8
    def test_one_product_from_four_sources(self):
        for slug in (
            "vatutina-33",
            "tech-sklad",
            "kirova-41",
            "kosta-199",
            "dovatora-5",
        ):
            self.stock(slug, 1)
        taken, _ = self.plan("vatutina-33", 4)
        self.assertEqual(taken, {"vatutina-33": 1, "tech-sklad": 1, "kirova-41": 1, "kosta-199": 1})
        self.assertNotIn("dovatora-5", self.reserved())

    # 9
    def test_insufficient_network_rolls_back_whole_order(self):
        other = _product("B")
        self.stock("vatutina-33", 1, product=other)
        self.stock("vatutina-33", 1)
        self.stock("tech-sklad", 1)
        self.stock("kirova-41", 1)
        resp = self.client.post(
            "/api/v1/orders/",
            _payload(self.s["vatutina-33"], [(other, 1), (self.product, 5)]),
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertFalse(Order.objects.exists())
        self.assertFalse(OrderItem.objects.exists())
        self.assertEqual(self.reserved(), {})
        self.assertEqual(self.reserved(other), {})
        self.assertFalse(StockMovement.objects.filter(operation=StockMovement.OP_RESERVE, success=True).exists())

    def test_insufficient_in_caller_transaction_leaves_no_reserve(self):
        self.stock("vatutina-33", 1)
        self.stock("tech-sklad", 1)
        with self.assertRaises(InsufficientStockAtStore), transaction.atomic():
            self.plan("vatutina-33", 3)
        self.assertEqual(self.reserved(), {})

    # 10
    def test_reserved_stock_is_not_available(self):
        self.stock("tech-sklad", 3, reserved=3)
        self.stock("kirova-41", 1)
        self.assertFalse(
            can_fulfill_pickup_quantity(
                product_id=self.product.pk,
                quantity=2,
                pickup_store=self.s["vatutina-33"],
            )
        )
        taken, _ = self.plan("vatutina-33", 1)
        self.assertEqual(taken, {"kirova-41": 1})
        self.assertEqual(self.reserved(), {"tech-sklad": 3, "kirova-41": 1})

    # 11
    def test_pickup_store_not_rechecked_as_source(self):
        self.stock("vatutina-33", 1)
        self.stock("kirova-41", 1)
        with patch(
            "apps.stores.pickup_priority.pickup_source_slugs",
            return_value=("vatutina-33", "kirova-41"),
        ):
            taken, _ = self.plan("vatutina-33", 2)
            self.assertEqual(taken, {"vatutina-33": 1, "kirova-41": 1})
            with self.assertRaises(InsufficientStockAtStore), transaction.atomic():
                self.plan("vatutina-33", 1)
        self.assertEqual(self.reserved(), {"vatutina-33": 1, "kirova-41": 1})

    # 12
    def test_inactive_source_is_excluded(self):
        Store.objects.filter(pk=self.s["kirova-41"].pk).update(is_active=False)
        self.stock("kirova-41", 5)
        self.stock("kosta-199", 2)
        with self.assertLogs("integrations.onec.orders", "WARNING") as logs:
            taken, _ = self.plan("vatutina-33", 2)
        self.assertEqual(taken, {"kosta-199": 2})
        self.assertTrue(any("skipped=kirova-41" in line for line in logs.output))
        self.assertEqual(self.reserved(), {"kosta-199": 2})

    # 13
    def test_unknown_slug_in_config_is_skipped_safely(self):
        path = _write_config(
            self.tmp,
            "ghost.json",
            _valid_config(
                {
                    "vatutina-33": ["ghost-store", "kirova-41"],
                    "kirova-41": ["ghost-store", "vatutina-33"],
                    "ghost-store": ["vatutina-33", "kirova-41"],
                }
            ),
        )
        self.stock("kirova-41", 1)
        self.stock("tech-sklad", 5)
        with override_settings(PICKUP_SOURCE_PRIORITY_FILE=path):
            with self.assertLogs("integrations.onec.orders", "WARNING") as logs:
                taken, _ = self.plan("vatutina-33", 1)
            self.assertEqual(taken, {"kirova-41": 1})
            self.assertTrue(any("skipped=ghost-store" in line for line in logs.output))
            # Точка выдачи без очереди в конфиге — только свой остаток.
            with self.assertRaises(InsufficientStockAtStore), transaction.atomic():
                self.plan("kosta-199", 1)
        self.assertEqual(self.reserved(), {"kirova-41": 1})

    # 14
    def test_invalid_config_means_local_only(self):
        path = _write_config(self.tmp, "bad.json", '{"version": 3, "pickup_source_priority": ')
        self.stock("vatutina-33", 1)
        self.stock("tech-sklad", 5)
        self.stock("kirova-41", 5)
        with override_settings(PICKUP_SOURCE_PRIORITY_FILE=path):
            with self.assertRaises(InsufficientStockAtStore), transaction.atomic():
                self.plan("vatutina-33", 2)
            self.assertEqual(self.reserved(), {})
            self.assertFalse(
                can_fulfill_pickup_quantity(
                    product_id=self.product.pk,
                    quantity=2,
                    pickup_store=self.s["vatutina-33"],
                )
            )
            taken, needs = self.plan("vatutina-33", 1)
        self.assertEqual(taken, {"vatutina-33": 1})
        self.assertFalse(needs)
        self.assertEqual(self.reserved(), {"vatutina-33": 1})

    # 15
    def test_cancel_releases_every_source(self):
        self.stock("vatutina-33", 1)
        self.stock("tech-sklad", 3)
        self.stock("kirova-41", 2)
        resp = self.client.post(
            "/api/v1/orders/",
            _payload(self.s["vatutina-33"], [(self.product, 5)]),
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        order = Order.objects.get(pk=resp.json()["id"])
        self.assertEqual(order.store_id, self.s["vatutina-33"].pk)
        self.assertEqual(order.transfer_state, Order.TRANSFER_AWAITING_ARRIVAL)
        self.assertEqual(
            self.item_sources(order),
            {"vatutina-33": 1, "tech-sklad": 3, "kirova-41": 1},
        )

        cancel_order_and_release_stock(order, reason="test_cancel")
        cancel_order_and_release_stock(order, reason="test_cancel_again")
        order.refresh_from_db()
        self.assertTrue(order.is_cancelled())
        self.assertEqual(self.reserved(), {})
        self.assertEqual(
            StockMovement.objects.filter(order=order, operation=StockMovement.OP_RELEASE, success=True).count(),
            order.items.count(),
        )
        quantities = dict(Stock.objects.filter(product=self.product).values_list("store__slug", "quantity"))
        self.assertEqual(quantities, {"vatutina-33": 1, "tech-sklad": 3, "kirova-41": 2})

    # 16
    def test_repeated_checkout_with_same_key_does_not_duplicate(self):
        self.stock("vatutina-33", 1)
        self.stock("tech-sklad", 5)
        body = _payload(self.s["vatutina-33"], [(self.product, 3)])
        first = self.client.post("/api/v1/orders/", body, format="json", HTTP_X_IDEMPOTENCY_KEY="psp-idem-1")
        second = self.client.post("/api/v1/orders/", body, format="json", HTTP_X_IDEMPOTENCY_KEY="psp-idem-1")
        self.assertEqual(first.status_code, 201, first.content)
        self.assertEqual(second.status_code, 201, second.content)
        self.assertEqual(first.json()["id"], second.json()["id"])
        self.assertEqual(Order.objects.count(), 1)
        self.assertEqual(self.reserved(), {"vatutina-33": 1, "tech-sklad": 2})
        self.assertEqual(
            StockMovement.objects.filter(operation=StockMovement.OP_RESERVE, success=True).count(),
            2,
        )

    # 18
    def test_products_in_one_order_are_sourced_independently(self):
        other = _product("B")
        self.stock("vatutina-33", 1)
        self.stock("tech-sklad", 1, product=other)
        self.stock("kirova-41", 1, product=other)
        self.stock("kosta-199", 5, product=other)
        resp = self.client.post(
            "/api/v1/orders/",
            _payload(self.s["vatutina-33"], [(self.product, 1), (other, 2)]),
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        order = Order.objects.get(pk=resp.json()["id"])
        self.assertEqual(self.item_sources(order), {"vatutina-33": 1})
        self.assertEqual(self.item_sources(order, other), {"tech-sklad": 1, "kirova-41": 1})
        self.assertEqual(self.reserved(other), {"tech-sklad": 1, "kirova-41": 1})
        self.assertEqual(order.transfer_state, Order.TRANSFER_AWAITING_ARRIVAL)

    # 19
    def test_delivery_stays_local_only(self):
        self.stock("tech-sklad", 5)
        self.stock("kirova-41", 5)
        blocked = self.client.post(
            "/api/v1/orders/",
            _payload(self.s["vatutina-33"], [(self.product, 1)], delivery_type="delivery"),
            format="json",
        )
        self.assertEqual(blocked.status_code, 400, blocked.content)
        self.assertEqual(self.reserved(), {})

        self.stock("vatutina-33", 1)
        ok = self.client.post(
            "/api/v1/orders/",
            _payload(self.s["vatutina-33"], [(self.product, 1)], delivery_type="delivery"),
            format="json",
        )
        self.assertEqual(ok.status_code, 201, ok.content)
        order = Order.objects.get(pk=ok.json()["id"])
        self.assertEqual(self.item_sources(order), {"vatutina-33": 1})
        self.assertEqual(order.transfer_state, Order.TRANSFER_NONE)

    def test_can_fulfill_follows_same_queue(self):
        self.stock("vatutina-33", 1)
        self.stock("tech-sklad", 2)
        self.stock("ardon-sovetov-1", 2)
        pickup = self.s["vatutina-33"]
        self.assertTrue(can_fulfill_pickup_quantity(product_id=self.product.pk, quantity=5, pickup_store=pickup))
        self.assertFalse(can_fulfill_pickup_quantity(product_id=self.product.pk, quantity=6, pickup_store=pickup))

    def test_onec_payload_keeps_pickup_and_source_warehouses(self):
        self.stock("vatutina-33", 1)
        self.stock("tech-sklad", 3)
        self.stock("kirova-41", 2)
        resp = self.client.post(
            "/api/v1/orders/",
            _payload(self.s["vatutina-33"], [(self.product, 5)]),
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        order = Order.objects.get(pk=resp.json()["id"])
        payload = build_order_payload(
            order,
            paid=False,
            client_id=CLIENT_ID,
            warehouse_id=resolve_warehouse_id(order),
        )
        validate_order_payload(payload)
        self.assertEqual(payload["warehouseId"], CONFIRMED["vatutina-33"].warehouse_id)
        by_source: dict[str, int] = {}
        for row in payload["items"]:
            by_source[row["sourceWarehouseId"]] = by_source.get(row["sourceWarehouseId"], 0) + row["quantity"]
        self.assertEqual(
            by_source,
            {
                CONFIRMED["vatutina-33"].warehouse_id: 1,
                CONFIRMED["tech-sklad"].warehouse_id: 3,
                CONFIRMED["kirova-41"].warehouse_id: 1,
            },
        )
        allocations = {a["sourceWarehouseId"]: a["reservedQuantity"] for a in payload["reserveAllocations"]}
        self.assertEqual(allocations, by_source)

    def test_check_command_accepts_confirmed_network(self):
        out = io.StringIO()
        call_command("check_pickup_source_priority", stdout=out, stderr=io.StringIO())
        self.assertIn("OK", out.getvalue())

    def test_check_command_reports_problems(self):
        Store.objects.filter(pk=self.s["kirova-41"].pk).update(is_active=False)
        Store.objects.filter(pk=self.s["tech-sklad"].pk).update(is_warehouse=False)
        err = io.StringIO()
        with self.assertRaises(CommandError):
            call_command("check_pickup_source_priority", stdout=io.StringIO(), stderr=err)
        self.assertIn("kirova-41: магазин неактивен", err.getvalue())
        self.assertIn("tech-sklad: is_warehouse=False", err.getvalue())


def _require_postgres():
    if os.getenv("RINGOO_TEST_POSTGRES", "").strip().lower() not in (
        "1",
        "true",
        "yes",
    ):
        raise unittest.SkipTest("Set RINGOO_TEST_POSTGRES=1 + config.settings.test_postgres")
    if connection.vendor != "postgresql":
        raise unittest.SkipTest("Requires PostgreSQL, got %s" % connection.vendor)


@override_settings(CELERY_TASK_ALWAYS_EAGER=True)
class PickupPriorityPostgresTests(TransactionTestCase):
    def setUp(self):
        _require_postgres()
        from tests.test_concurrency_postgres import _close_thread_connections

        self.addCleanup(_close_thread_connections)
        self.s = _network()

    def _stock(self, product, slug, qty):
        Stock.objects.create(product=product, store=self.s[slug], quantity=qty, reserved_quantity=0)

    def _parallel(self, requests):
        results: list[int] = []
        barrier = threading.Barrier(len(requests))

        def buy(store, product, qty):
            connections.close_all()
            barrier.wait()
            resp = APIClient().post("/api/v1/orders/", _payload(store, [(product, qty)]), format="json")
            results.append(resp.status_code)

        threads = [threading.Thread(target=buy, args=args) for args in requests]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        return sorted(results)

    def test_store_rows_locked_before_stock(self):
        product = _product("LOCK")
        self._stock(product, "vatutina-33", 1)
        with CaptureQueriesContext(connection) as ctx, transaction.atomic():
            plan_and_reserve_for_pickup(
                product=product,
                quantity=1,
                price=Decimal("1000.00"),
                pickup_store=self.s["vatutina-33"],
            )
        sqls = [q["sql"] for q in ctx.captured_queries]
        store_lock = next(
            i for i, sql in enumerate(sqls) if 'FROM "stores_store"' in sql and "FOR NO KEY UPDATE" in sql
        )
        stock_lock = next(i for i, sql in enumerate(sqls) if 'FROM "stores_stock"' in sql and "FOR UPDATE" in sql)
        self.assertLess(store_lock, stock_lock)
        self.assertIn('ORDER BY "stores_store"."id" ASC', sqls[store_lock])

    # 17
    def test_crossing_queues_do_not_deadlock_or_oversell(self):
        # vatutina-33 → tech-sklad, kirova-41; kirova-41 → tech-sklad, vatutina-33: встречный обход.
        for attempt in range(5):
            product = _product(f"X{attempt}")
            for slug in ("vatutina-33", "kirova-41", "tech-sklad"):
                self._stock(product, slug, 1)
            results = self._parallel([(self.s["vatutina-33"], product, 3), (self.s["kirova-41"], product, 3)])
            self.assertEqual(results, [201, 400], f"attempt {attempt}")
            for row in Stock.objects.filter(product=product):
                self.assertEqual(row.reserved_quantity, 1)
                self.assertLessEqual(row.reserved_quantity, row.quantity)

    def test_two_pickups_compete_for_last_warehouse_unit(self):
        product = _product("LAST")
        self._stock(product, "tech-sklad", 1)
        results = self._parallel([(self.s["vatutina-33"], product, 1), (self.s["dovatora-5"], product, 1)])
        self.assertEqual(results, [201, 400])
        self.assertEqual(Order.objects.filter(items__product=product).distinct().count(), 1)
        row = Stock.objects.get(product=product, store=self.s["tech-sklad"])
        self.assertEqual(row.reserved_quantity, 1)
