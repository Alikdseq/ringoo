"""
Публичная видимость дерева категорий (Задача №4):
отключённый предок скрывает всю ветку на витрине, не меняя данные потомков.
"""

from __future__ import annotations

import json
from decimal import Decimal

from django.core.cache import cache
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from apps.products.category_tree import hidden_category_ids
from apps.products.models import (
    DEACTIVATION_SOURCE_MANUAL,
    DEACTIVATION_SOURCE_NONE,
    DEACTIVATION_SOURCE_ONEC_DAILY_CATEGORIES,
    Category,
    Product,
)
from apps.stores.models import Stock, Store

CATEGORIES_URL = "/api/v1/products/categories/"
PRODUCTS_URL = "/api/v1/products/products/"


def _items(data):
    return data["results"] if isinstance(data, dict) and "results" in data else data


def _slugs(resp):
    assert resp.status_code == 200, resp.content
    return [row["slug"] for row in _items(resp.data)]


class _TreeMixin:
    """root → parent → child → grandchild; в каждой категории по товару."""

    def _build_tree(self):
        self.root = Category.objects.create(title="Root", slug="v-root", is_active=True)
        self.parent = Category.objects.create(
            title="Parent", slug="v-parent", onec_code="V-P", parent=self.root, is_active=True
        )
        self.child = Category.objects.create(
            title="Child", slug="v-child", onec_code="V-C", parent=self.parent, is_active=True
        )
        self.grandchild = Category.objects.create(
            title="Grand", slug="v-grand", onec_code="V-G", parent=self.child, is_active=True
        )
        self.root_prod = self._product("v-root-item", "Visible Rootphone", self.root, brand="RootBrand")
        self.parent_prod = self._product("v-parent-item", "Zorbax Parentphone", self.parent, brand="ZorbaxP")
        self.child_prod = self._product("v-child-item", "Zorbax Childphone", self.child, brand="ZorbaxC")
        self.grand_prod = self._product("v-grand-item", "Zorbax Grandphone", self.grandchild, brand="ZorbaxG")
        self.hidden_branch_products = [self.parent_prod, self.child_prod, self.grand_prod]

    def _product(self, slug, title, category, *, brand=""):
        return Product.objects.create(
            title=title,
            slug=slug,
            price=Decimal("100.00"),
            category=category,
            brand=brand,
            is_active=True,
        )

    def _disable_parent(self, source):
        Category.objects.filter(pk=self.parent.pk).update(is_active=False, deactivation_source=source)

    def _enable_parent(self):
        parent = Category.objects.get(pk=self.parent.pk)
        parent.is_active = True
        parent.deactivation_source = DEACTIVATION_SOURCE_NONE
        parent.save(update_fields=["is_active", "deactivation_source"])


class TestCategoryTreeVisibility(_TreeMixin, TestCase):
    def setUp(self):
        self.api = APIClient()
        self._build_tree()

    def _assert_branch_hidden(self):
        all_slugs = _slugs(self.api.get(CATEGORIES_URL))
        self.assertIn("v-root", all_slugs)
        for slug in ("v-parent", "v-child", "v-grand"):
            self.assertNotIn(slug, all_slugs)
        self.assertEqual(_slugs(self.api.get(CATEGORIES_URL, {"parent": "v-root"})), [])
        self.assertEqual(_slugs(self.api.get(CATEGORIES_URL, {"parent": "v-parent"})), [])
        self.assertEqual(_slugs(self.api.get(CATEGORIES_URL, {"parent": str(self.child.pk)})), [])
        self.assertEqual(_slugs(self.api.get(CATEGORIES_URL, {"is_active": "true"})), ["v-root"])
        for slug in ("v-parent", "v-child", "v-grand"):
            self.assertEqual(self.api.get(f"{CATEGORIES_URL}{slug}/").status_code, 404)

        listed = _slugs(self.api.get(PRODUCTS_URL))
        self.assertEqual(listed, ["v-root-item"])
        self.assertEqual(_slugs(self.api.get(PRODUCTS_URL, {"search": "Zorbax"})), [])
        self.assertEqual(_slugs(self.api.get(PRODUCTS_URL, {"category": "v-child"})), [])
        self.assertEqual(_slugs(self.api.get(PRODUCTS_URL, {"category": "v-root"})), ["v-root-item"])
        auto = self.api.get(f"{PRODUCTS_URL}autocomplete/", {"q": "Zorbax"})
        self.assertEqual(auto.status_code, 200)
        self.assertEqual(list(auto.data), [])
        brands = self.api.get(f"{PRODUCTS_URL}brands/").data
        self.assertEqual(list(brands), ["RootBrand"])
        models = self.api.get(f"{PRODUCTS_URL}product-models/")
        self.assertEqual(models.status_code, 200)
        self.assertNotIn("Zorbax", json.dumps(models.data, ensure_ascii=False))
        for product in self.hidden_branch_products:
            self.assertEqual(self.api.get(f"{PRODUCTS_URL}{product.slug}/").status_code, 404)

    def _assert_branch_visible(self):
        all_slugs = _slugs(self.api.get(CATEGORIES_URL))
        for slug in ("v-root", "v-parent", "v-child", "v-grand"):
            self.assertIn(slug, all_slugs)
        self.assertEqual(_slugs(self.api.get(CATEGORIES_URL, {"parent": "v-parent"})), ["v-child"])
        self.assertEqual(self.api.get(f"{CATEGORIES_URL}v-grand/").status_code, 200)
        listed = set(_slugs(self.api.get(PRODUCTS_URL)))
        self.assertEqual(listed, {"v-root-item", "v-parent-item", "v-child-item", "v-grand-item"})
        self.assertEqual(
            set(_slugs(self.api.get(PRODUCTS_URL, {"search": "Zorbax"}))),
            {"v-parent-item", "v-child-item", "v-grand-item"},
        )
        auto = self.api.get(f"{PRODUCTS_URL}autocomplete/", {"q": "Zorbax"})
        self.assertEqual(len(auto.data), 3)
        self.assertIn("ZorbaxG", list(self.api.get(f"{PRODUCTS_URL}brands/").data))
        models = self.api.get(f"{PRODUCTS_URL}product-models/")
        self.assertIn("Zorbax", json.dumps(models.data, ensure_ascii=False))
        for product in self.hidden_branch_products:
            self.assertEqual(self.api.get(f"{PRODUCTS_URL}{product.slug}/").status_code, 200)

    def test_branch_visible_by_default(self):
        self._assert_branch_visible()

    def test_manually_disabled_parent_hides_branch(self):
        self._disable_parent(DEACTIVATION_SOURCE_MANUAL)
        self._assert_branch_hidden()

    def test_auto_disabled_parent_hides_branch(self):
        self._disable_parent(DEACTIVATION_SOURCE_ONEC_DAILY_CATEGORIES)
        self._assert_branch_hidden()

    def test_reenabling_parent_restores_branch(self):
        self._disable_parent(DEACTIVATION_SOURCE_MANUAL)
        self._assert_branch_hidden()
        self._enable_parent()
        self._assert_branch_visible()

    def test_descendants_physical_state_unchanged(self):
        before = {
            "cat": list(
                Category.objects.filter(pk__in=[self.child.pk, self.grandchild.pk])
                .order_by("slug")
                .values("is_active", "deactivation_source", "deactivated_at")
            ),
            "prod": list(
                Product.objects.filter(pk__in=[p.pk for p in self.hidden_branch_products])
                .order_by("slug")
                .values("is_active", "deactivation_source", "deactivated_at")
            ),
        }
        self._disable_parent(DEACTIVATION_SOURCE_MANUAL)
        self._assert_branch_hidden()
        after = {
            "cat": list(
                Category.objects.filter(pk__in=[self.child.pk, self.grandchild.pk])
                .order_by("slug")
                .values("is_active", "deactivation_source", "deactivated_at")
            ),
            "prod": list(
                Product.objects.filter(pk__in=[p.pk for p in self.hidden_branch_products])
                .order_by("slug")
                .values("is_active", "deactivation_source", "deactivated_at")
            ),
        }
        self.assertEqual(before, after)
        self.assertTrue(all(row["is_active"] for row in after["cat"] + after["prod"]))

    def test_multi_level_root_disabled_hides_everything_below(self):
        Category.objects.filter(pk=self.root.pk).update(is_active=False)
        self.assertEqual(_slugs(self.api.get(CATEGORIES_URL)), [])
        self.assertEqual(_slugs(self.api.get(PRODUCTS_URL)), [])
        self.assertEqual(self.api.get(f"{PRODUCTS_URL}v-grand-item/").status_code, 404)

    def test_middle_level_disabled_keeps_upper_levels(self):
        Category.objects.filter(pk=self.child.pk).update(is_active=False)
        self.assertEqual(
            set(_slugs(self.api.get(PRODUCTS_URL))), {"v-root-item", "v-parent-item"}
        )
        self.assertEqual(_slugs(self.api.get(CATEGORIES_URL, {"parent": "v-parent"})), [])
        self.assertEqual(self.api.get(f"{CATEGORIES_URL}v-parent/").status_code, 200)

    def test_home_collections_exclude_hidden_branch(self):
        Product.objects.filter(pk__in=[self.root_prod.pk, self.grand_prod.pk]).update(
            show_in_popular_now=True, show_in_todays_products=True
        )
        self._disable_parent(DEACTIVATION_SOURCE_MANUAL)
        for url in (f"{PRODUCTS_URL}home/popular-now/", f"{PRODUCTS_URL}home/todays/"):
            slugs = [row["slug"] for row in self.api.get(url).data["results"]]
            self.assertIn("v-root-item", slugs, url)
            self.assertNotIn("v-grand-item", slugs, url)

    def test_store_products_exclude_hidden_branch(self):
        store = Store.objects.create(
            name="S", slug="v-store", address="A", city="City", is_active=True, is_warehouse=False
        )
        for product in (self.root_prod, self.grand_prod):
            Stock.objects.create(product=product, store=store, quantity=2, reserved_quantity=0)
        url = f"/api/v1/stores/by-slug/{store.slug}/products/"
        self.assertEqual(set(_slugs(self.api.get(url))), {"v-root-item", "v-grand-item"})
        self._disable_parent(DEACTIVATION_SOURCE_MANUAL)
        self.assertEqual(_slugs(self.api.get(url)), ["v-root-item"])


class TestHiddenCategoryIds(_TreeMixin, TestCase):
    def setUp(self):
        self._build_tree()

    def test_single_query(self):
        self._disable_parent(DEACTIVATION_SOURCE_MANUAL)
        with self.assertNumQueries(1):
            hidden = hidden_category_ids()
        self.assertEqual(hidden, {self.parent.pk, self.child.pk, self.grandchild.pk})

    def test_cycles_do_not_loop(self):
        a = Category.objects.create(title="A", slug="cyc-a", is_active=True)
        b = Category.objects.create(title="B", slug="cyc-b", is_active=True, parent=a)
        Category.objects.filter(pk=a.pk).update(parent=b)
        c = Category.objects.create(title="C", slug="cyc-c", is_active=False)
        d = Category.objects.create(title="D", slug="cyc-d", is_active=True, parent=c)
        Category.objects.filter(pk=c.pk).update(parent=d)

        hidden = hidden_category_ids()
        self.assertNotIn(a.pk, hidden)
        self.assertNotIn(b.pk, hidden)
        self.assertIn(c.pk, hidden)
        self.assertIn(d.pk, hidden)

        resp = APIClient().get(CATEGORIES_URL)
        slugs = _slugs(resp)
        self.assertIn("cyc-a", slugs)
        self.assertNotIn("cyc-d", slugs)

    def test_query_count_does_not_grow_with_depth(self):
        def build_chain(prefix: str, depth: int):
            parent = None
            for level in range(depth):
                parent = Category.objects.create(
                    title=f"{prefix}{level}", slug=f"{prefix}-{level}", parent=parent, is_active=True
                )
            Product.objects.create(
                title=f"{prefix} leaf", slug=f"{prefix}-leaf", price=Decimal("1"),
                category=parent, is_active=True,
            )
            return parent

        api = APIClient()

        build_chain("shallow", 3)
        with CaptureQueriesContext(connection) as shallow_list:
            self.assertEqual(api.get(PRODUCTS_URL).status_code, 200)
        with CaptureQueriesContext(connection) as shallow_detail:
            self.assertEqual(api.get(f"{PRODUCTS_URL}shallow-leaf/").status_code, 200)

        Category.objects.filter(slug="shallow-0").update(is_active=False)
        build_chain("deep", 30)
        with CaptureQueriesContext(connection) as deep_list:
            self.assertEqual(api.get(PRODUCTS_URL).status_code, 200)
        with CaptureQueriesContext(connection) as deep_detail:
            self.assertEqual(api.get(f"{PRODUCTS_URL}deep-leaf/").status_code, 200)

        self.assertEqual(len(deep_list), len(shallow_list))
        self.assertEqual(len(deep_detail), len(shallow_detail))


@override_settings(
    CACHES={
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "tree-visibility-cache",
        },
        "sessions": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "tree-visibility-cache-sessions",
        },
    }
)
class TestVisibilityCacheInvalidation(_TreeMixin, TestCase):
    def setUp(self):
        cache.clear()
        self.api = APIClient()
        self._build_tree()

    def _warm(self):
        self.assertIn("v-child", _slugs(self.api.get(CATEGORIES_URL)))
        self.assertIn("v-child-item", _slugs(self.api.get(PRODUCTS_URL)))
        self.assertEqual(self.api.get(f"{PRODUCTS_URL}v-child-item/").status_code, 200)

    def test_parent_save_invalidates_cached_category_and_product_responses(self):
        self._warm()
        parent = Category.objects.get(pk=self.parent.pk)
        parent.is_active = False
        # Кэш инвалидируется после commit (TestCase эмулирует его через on_commit-хуки).
        with self.captureOnCommitCallbacks(execute=True):
            parent.save(update_fields=["is_active"])
        self.assertNotIn("v-child", _slugs(self.api.get(CATEGORIES_URL)))
        self.assertNotIn("v-child-item", _slugs(self.api.get(PRODUCTS_URL)))
        self.assertEqual(self.api.get(f"{PRODUCTS_URL}v-child-item/").status_code, 404)

        with self.captureOnCommitCallbacks(execute=True):
            self._enable_parent()
        self._warm()

    def test_daily_sync_bulk_update_invalidates_cached_responses(self):
        from integrations.onec.categories_sync import run_daily_categories_sync

        self._warm()
        xml = (
            '<?xml version="1.0" encoding="utf-8"?><Папки>'
            '<Папка code="V-OTHER" name="Other" parentCode="" />'
            "</Папки>"
        )
        with self.captureOnCommitCallbacks(execute=True):
            res = run_daily_categories_sync(folders_xml=xml)
        self.assertTrue(res["applied"])
        self.assertNotIn("v-child", _slugs(self.api.get(CATEGORIES_URL)))
        self.assertNotIn("v-child-item", _slugs(self.api.get(PRODUCTS_URL)))


class TestCartUnaffectedByBranchVisibility(_TreeMixin, TestCase):
    """Корзина/оформление: существующая логика (проверка только Product.is_active) не изменена."""

    def setUp(self):
        self._build_tree()
        self.store = Store.objects.create(
            name="S", slug="v-cart-store", address="A", city="City", is_active=True, is_warehouse=False
        )
        Stock.objects.create(product=self.grand_prod, store=self.store, quantity=3, reserved_quantity=0)
        self._disable_parent(DEACTIVATION_SOURCE_MANUAL)

    def test_cart_add_and_product_stock_behave_as_before(self):
        api = APIClient()
        resp = api.post(
            "/api/v1/cart/items/",
            {"product": str(self.grand_prod.pk), "quantity": 1, "store": str(self.store.pk)},
            format="json",
        )
        self.assertIn(resp.status_code, (200, 201), resp.content)
        stock = api.get(f"{PRODUCTS_URL}{self.grand_prod.pk}/stock/")
        self.assertEqual(stock.status_code, 200, stock.content)
