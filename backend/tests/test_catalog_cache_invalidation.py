"""
Единая инвалидация кэша каталога (Задача №5, этап 2): invalidate_catalog + on_commit.

Проверяется наблюдаемое поведение — версии в кэше и ответы публичного API, — а не
только факт вызова helper. Реальные commit/rollback — через TransactionTestCase.
"""

from __future__ import annotations

import threading
from decimal import Decimal
from unittest.mock import patch

import fakeredis
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import transaction
from django.db.models.signals import post_save
from django.test import SimpleTestCase, TransactionTestCase, override_settings
from rest_framework.test import APIClient

from apps.products import catalog_analytics
from apps.products.cache_utils import (
    CATEGORIES_VERSION_KEY,
    PRODUCTS_VERSION_KEY,
    SCOPE_CATEGORIES,
    SCOPE_HOME_COLLECTIONS,
    SCOPE_PRODUCTS,
    STATUS_FAILED,
    STATUS_OK,
    invalidate_catalog,
)
from apps.products.models import Category, Product, ProductSpec
from apps.products.signals import _invalidate_catalog_cache
from apps.products.sync_models import OneCCatalogSyncLog
from apps.stores.models import Stock
from integrations.onec.catalog_sync import run_catalog_import
from integrations.onec.importer import (
    ImportMode,
    SnapshotPolicy,
    plan_catalog_import_from_xml_strings,
)
from integrations.onec.plan_store import persist_plan_after_dry_run
from tests.onec_test_utils import ensure_confirmed_stores
from tests.test_onec_full_snapshot_hourly import BESLAN, FOLDERS, _row, _rows_for_all_warehouses, _xml

User = get_user_model()

PRODUCTS_URL = "/api/v1/products/products/"
CATEGORIES_URL = "/api/v1/products/categories/"


def _locmem(location: str) -> dict:
    return {
        "default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": location},
        "sessions": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": f"{location}-s"},
    }


def _fake_redis(server: fakeredis.FakeServer, url: str) -> dict:
    return {
        "default": {
            "BACKEND": "django_redis.cache.RedisCache",
            "LOCATION": url,
            "KEY_PREFIX": "ringoo",
            "OPTIONS": {
                "CLIENT_CLASS": "django_redis.client.DefaultClient",
                "CONNECTION_POOL_KWARGS": {"connection_class": fakeredis.FakeRedisConnection, "server": server},
            },
        },
        "sessions": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": "fake-redis-s"},
    }


def _pv() -> int:
    return cache.get(PRODUCTS_VERSION_KEY) or 0


def _cv() -> int:
    return cache.get(CATEGORIES_VERSION_KEY) or 0


def _seed_home_keys() -> None:
    cache.set(catalog_analytics.CACHE_KEY_POPULAR, ["x"], 600)
    cache.set(catalog_analytics.CACHE_KEY_TODAYS, ["y"], 600)


def _home_keys_present() -> bool:
    return (
        cache.get(catalog_analytics.CACHE_KEY_POPULAR) is not None
        or cache.get(catalog_analytics.CACHE_KEY_TODAYS) is not None
    )


def _items(resp):
    assert resp.status_code == 200, resp.content
    data = resp.json()
    return data["results"] if isinstance(data, dict) and "results" in data else data


@override_settings(CACHES=_locmem("catalog-inv-tx"))
class InvalidateCatalogTransactionTests(TransactionTestCase):
    """Тесты 1–4: до commit / после commit / rollback / группировка."""

    def setUp(self):
        cache.clear()
        self.cat = Category.objects.create(title="Phones", slug="inv-phones")
        self.product = Product.objects.create(
            title="Phone", slug="inv-phone", price=Decimal("100.00"), category=self.cat
        )
        self.api = APIClient()

    def test_1_no_change_before_commit_2_bump_after_commit(self):
        before = _pv()
        with transaction.atomic():
            self.product.price = Decimal("150.00")
            self.product.save(update_fields=["price", "updated_at"])
            # Внутри транзакции версия не меняется: конкурентный читатель не
            # закэширует старые данные под новой версией.
            self.assertEqual(_pv(), before)
        self.assertEqual(_pv(), before + 1)

    def test_2_public_api_shows_new_price_after_commit(self):
        url = f"{PRODUCTS_URL}inv-phone/"
        self.assertEqual(Decimal(str(self.api.get(url).json()["price"])), Decimal("100.00"))
        with transaction.atomic():
            Product.objects.filter(pk=self.product.pk).update(price=Decimal("175.00"))
            invalidate_catalog({SCOPE_PRODUCTS}, reason="test")
            # До commit кэш отдаёт прежний ответ (данные не видны до commit).
            self.assertEqual(Decimal(str(self.api.get(url).json()["price"])), Decimal("100.00"))
        self.assertEqual(Decimal(str(self.api.get(url).json()["price"])), Decimal("175.00"))

    def test_3_rollback_does_not_invalidate(self):
        _seed_home_keys()
        p_before, c_before = _pv(), _cv()
        with self.assertRaises(RuntimeError):
            with transaction.atomic():
                self.product.title = "Rolled back"
                self.product.save()
                self.cat.title = "Rolled back"
                self.cat.save()
                invalidate_catalog({SCOPE_PRODUCTS, SCOPE_CATEGORIES, SCOPE_HOME_COLLECTIONS}, reason="test")
                raise RuntimeError("boom")
        self.assertEqual((_pv(), _cv()), (p_before, c_before))
        self.assertTrue(_home_keys_present())

        # Следующая транзакция после rollback инвалидирует штатно (группа не «залипла»).
        with transaction.atomic():
            self.product.save()
        self.assertEqual(_pv(), p_before + 1)

    def test_3b_rolled_back_savepoint_only(self):
        before = _pv()
        with transaction.atomic():
            try:
                with transaction.atomic():
                    invalidate_catalog({SCOPE_PRODUCTS}, reason="inner")
                    raise RuntimeError("inner")
            except RuntimeError:
                pass
        self.assertEqual(_pv(), before)

        with transaction.atomic():
            try:
                with transaction.atomic():
                    invalidate_catalog({SCOPE_PRODUCTS}, reason="inner")
                    raise RuntimeError("inner")
            except RuntimeError:
                pass
            invalidate_catalog({SCOPE_PRODUCTS}, reason="outer")
        self.assertEqual(_pv(), before + 1)

    def test_4_many_writes_grouped_into_single_invalidation(self):
        stores = ensure_confirmed_stores()
        store_list = list(stores.values())
        _seed_home_keys()
        p_before, c_before = _pv(), _cv()
        with patch.object(
            catalog_analytics,
            "invalidate_home_collection_cache",
            wraps=catalog_analytics.invalidate_home_collection_cache,
        ) as home:
            with transaction.atomic():
                for i in range(20):
                    Product.objects.create(
                        title=f"P{i}", slug=f"inv-p{i}", price=Decimal("10"), category=self.cat
                    )
                for store in store_list:
                    Stock.objects.create(product=self.product, store=store, quantity=3)
                self.cat.title = "Phones 2"
                self.cat.save()
                ProductSpec.objects.create(product=self.product, name="RAM", value="8 GB")
                handle = invalidate_catalog({SCOPE_PRODUCTS}, reason="explicit")
                self.assertEqual(handle.status, "pending")
                home.assert_not_called()
            home.assert_called_once()
        self.assertEqual(_pv(), p_before + 1)
        self.assertEqual(_cv(), c_before + 1)
        self.assertFalse(_home_keys_present())
        self.assertEqual(handle.status, STATUS_OK)
        self.assertEqual(handle.scopes, {SCOPE_PRODUCTS, SCOPE_CATEGORIES, SCOPE_HOME_COLLECTIONS})
        self.assertIn("explicit", handle.reasons)
        self.assertIn("signal:stock", handle.reasons)
        self.assertIsNotNone(handle.invalidated_at)

    def test_outside_transaction_runs_immediately(self):
        before = _pv()
        handle = invalidate_catalog(SCOPE_PRODUCTS, reason="direct")
        self.assertEqual(handle.status, STATUS_OK)
        self.assertEqual(_pv(), before + 1)
        self.assertEqual(handle.versions[SCOPE_PRODUCTS], before + 1)

    def test_unknown_scope_rejected(self):
        with self.assertRaises(ValueError):
            invalidate_catalog({"brands"}, reason="x")


class InvalidateCatalogRedisTests(SimpleTestCase):
    """Тест 5 и 13 на реальном клиенте django-redis (fakeredis-сервер)."""

    def setUp(self):
        self.server = fakeredis.FakeServer()
        self.override = override_settings(
            CACHES=_fake_redis(self.server, f"redis://catalog-inv-{id(self)}:6379/1")
        )
        self.override.enable()
        self.addCleanup(self.override.disable)
        cache.clear()

    def test_5_concurrent_invalidations_lose_no_increments(self):
        threads_n, per_thread = 8, 50
        barrier = threading.Barrier(threads_n)
        errors: list[BaseException] = []

        def worker():
            try:
                barrier.wait()
                for _ in range(per_thread):
                    handle = invalidate_catalog({SCOPE_PRODUCTS, SCOPE_CATEGORIES}, reason="concurrent")
                    assert handle.status == STATUS_OK, handle.error
            except BaseException as exc:  # noqa: BLE001
                errors.append(exc)

        threads = [threading.Thread(target=worker) for _ in range(threads_n)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])
        self.assertEqual(_pv(), threads_n * per_thread)
        self.assertEqual(_cv(), threads_n * per_thread)

    def test_missing_key_and_legacy_value_compatible(self):
        self.assertIsNone(cache.get(PRODUCTS_VERSION_KEY))
        self.assertEqual(invalidate_catalog(SCOPE_PRODUCTS, reason="t").versions[SCOPE_PRODUCTS], 1)
        cache.set(PRODUCTS_VERSION_KEY, 41, timeout=None)  # формат прежнего bump (get+set)
        self.assertEqual(invalidate_catalog(SCOPE_PRODUCTS, reason="t").versions[SCOPE_PRODUCTS], 42)
        self.assertEqual(cache.get(PRODUCTS_VERSION_KEY), 42)

    @patch("apps.products.cache_utils.time.sleep")
    def test_13_redis_down_is_reported_not_swallowed(self, _sleep):
        cache.set(PRODUCTS_VERSION_KEY, 5, timeout=None)
        self.server.connected = False
        with self.assertLogs("apps.products.cache_utils", level="ERROR") as logs:
            handle = invalidate_catalog({SCOPE_PRODUCTS, SCOPE_CATEGORIES}, reason="redis-down", run_id="r1")
        self.assertEqual(handle.status, STATUS_FAILED)
        self.assertFalse(handle.ok)
        self.assertEqual(sorted(handle.failed_scopes), [SCOPE_CATEGORIES, SCOPE_PRODUCTS])
        self.assertIn("ConnectionError", handle.error)
        self.assertIsNone(handle.invalidated_at)
        joined = "\n".join(logs.output)
        self.assertIn("scope=products", joined)
        self.assertIn("failed_scopes=", joined)
        self.assertIn("r1", joined)
        self.assertEqual(_sleep.call_count, 4)  # 2 области × (3 попытки − 1)

        self.server.connected = True
        self.assertEqual(_pv(), 5)
        recovered = invalidate_catalog(SCOPE_PRODUCTS, reason="recovered")
        self.assertEqual(recovered.status, STATUS_OK)
        self.assertEqual(_pv(), 6)


@override_settings(CACHES=_locmem("catalog-inv-apply"), ADMIN_OTP_ENABLED=False)
class CatalogApplyInvalidationTests(TransactionTestCase):
    """Тесты 6, 7, 13 (APPLY), 14 и ручной APPLY через Admin API."""

    def setUp(self):
        cache.clear()
        self.stores = ensure_confirmed_stores()
        self.cat = Category.objects.create(title="Phones", slug="apply-c", onec_code="F1")
        self.product = Product.objects.create(
            title="Phone",
            slug="apply-phone",
            sku="N-FS",
            onec_code="N-FS",
            price=Decimal("100.00"),
            category=self.cat,
            is_active=True,
        )
        Stock.objects.create(product=self.product, store=self.stores[BESLAN], quantity=1, onec_series_id="")
        self.api = APIClient()

    def _plan_id(self, *, qty: int = 1, price: str = "100.00") -> str:
        plan = plan_catalog_import_from_xml_strings(
            FOLDERS,
            _xml(
                *_rows_for_all_warehouses("N-ANCHOR"),
                _row("N-FS", qty, sklad=self.stores[BESLAN].onec_warehouse_name, sklad_id=BESLAN, price=price, name="Phone"),
            ),
            mode=ImportMode.APPLY,
            snapshot_policy=SnapshotPolicy.FULL_SNAPSHOT.value,
        )
        self.assertTrue(plan.apply_allowed, plan.apply_blockers)
        return str(persist_plan_after_dry_run(plan).plan_id)

    def _apply(self, plan_id: str) -> dict:
        return run_catalog_import(
            dry_run=False,
            from_api=False,
            plan_id=plan_id,
            snapshot_policy=SnapshotPolicy.FULL_SNAPSHOT.value,
            full_snapshot_acknowledged=True,
        )

    def _detail(self) -> dict:
        resp = self.api.get(f"{PRODUCTS_URL}apply-phone/")
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.json()

    def _disconnect_model_signals(self):
        """Изолировать явную инвалидацию APPLY от post_save Product/Category."""
        for model, uid in ((Product, "product"), (Category, "category")):
            dispatch_uid = f"products.cache_invalidate.{uid}"
            post_save.disconnect(sender=model, dispatch_uid=dispatch_uid)
            self.addCleanup(
                post_save.connect, _invalidate_catalog_cache, sender=model, dispatch_uid=dispatch_uid
            )

    def test_6_stock_only_apply_invalidates_once_after_commit(self):
        plan_id = self._plan_id(qty=5)
        before_qty = self._detail()["available_quantity_total"]
        self._disconnect_model_signals()
        before = _pv()

        res = self._apply(plan_id)

        self.assertEqual(res["status"], OneCCatalogSyncLog.STATUS_SUCCESS)
        self.assertEqual(_pv(), before + 1)
        log = OneCCatalogSyncLog.objects.get(run_id=res["run_id"])
        inv = log.summary["cache_invalidation"]
        self.assertEqual(inv["status"], STATUS_OK)
        self.assertIn("onec_catalog_apply", inv["reasons"])
        self.assertIn(SCOPE_PRODUCTS, inv["scopes"])
        self.assertEqual(inv["versions"][SCOPE_PRODUCTS], before + 1)
        self.assertIsNotNone(log.summary["applied_at"])
        self.assertIsNotNone(log.summary["cache_invalidated_at"])
        self.assertLessEqual(log.summary["applied_at"], log.summary["cache_invalidated_at"])

        after_qty = self._detail()["available_quantity_total"]
        self.assertNotEqual(after_qty, before_qty)
        cache.clear()
        self.assertEqual(self._detail()["available_quantity_total"], after_qty)

    def test_7_price_change_apply_invalidates_and_api_shows_new_price(self):
        plan_id = self._plan_id(price="250.00")
        self.assertEqual(Decimal(str(self._detail()["price"])), Decimal("100.00"))
        before = _pv()

        res = self._apply(plan_id)

        self.assertEqual(res["status"], OneCCatalogSyncLog.STATUS_SUCCESS)
        # Одна инвалидация на весь APPLY, несмотря на сигналы каждого product/category.save.
        self.assertEqual(_pv(), before + 1)
        self.assertEqual(Decimal(str(self._detail()["price"])), Decimal("250.00"))

    def test_14_apply_rollback_does_not_invalidate(self):
        plan_id = self._plan_id(qty=7, price="300.00")
        _seed_home_keys()
        p_before, c_before = _pv(), _cv()
        with patch(
            "integrations.onec.importer.diagnose_reserved_over_quantity",
            side_effect=RuntimeError("fail after writes"),
        ):
            res = self._apply(plan_id)
        self.assertEqual(res["status"], OneCCatalogSyncLog.STATUS_FAILED)
        self.product.refresh_from_db()
        self.assertEqual(self.product.price, Decimal("100.00"))
        self.assertEqual((_pv(), _cv()), (p_before, c_before))
        self.assertTrue(_home_keys_present())
        log = OneCCatalogSyncLog.objects.get(run_id=res["run_id"])
        self.assertNotIn("cache_invalidation", log.summary)

    @patch("apps.products.cache_utils.time.sleep")
    def test_13_apply_with_failed_invalidation_is_flagged_in_synclog(self, _sleep):
        plan_id = self._plan_id(price="260.00")
        with patch(
            "django.core.cache.backends.locmem.LocMemCache.incr",
            side_effect=ConnectionError("redis down"),
        ), self.assertLogs("integrations.onec.catalog_sync", level="ERROR"):
            res = self._apply(plan_id)

        self.product.refresh_from_db()
        self.assertEqual(self.product.price, Decimal("260.00"))  # данные закоммичены
        log = OneCCatalogSyncLog.objects.get(run_id=res["run_id"])
        inv = log.summary["cache_invalidation"]
        self.assertEqual(inv["status"], STATUS_FAILED)
        self.assertIn(SCOPE_PRODUCTS, inv["failed_scopes"])
        self.assertIsNone(log.summary["cache_invalidated_at"])
        self.assertIsNotNone(log.summary["applied_at"])
        types = [m.get("type") for m in log.error_messages if isinstance(m, dict)]
        self.assertIn("cache_invalidation_failed", types)

    @override_settings(ONE_C_API_ENABLED=True)
    def test_manual_admin_apply_invalidates(self):
        admin = User.objects.create_user(phone="79005550101", password="pass", is_staff=True, is_superuser=True)
        plan_id = self._plan_id(price="199.00")
        self.assertEqual(Decimal(str(self._detail()["price"])), Decimal("100.00"))
        before = _pv()
        client = APIClient()
        client.force_authenticate(user=admin)
        resp = client.post(
            "/api/v1/admin/onec/sync/apply/",
            {"confirm": True, "plan_id": plan_id, "full_snapshot_acknowledged": True},
            format="json",
        )
        self.assertEqual(resp.status_code, 202, resp.content)
        self.assertEqual(_pv(), before + 1)
        self.assertEqual(Decimal(str(self._detail()["price"])), Decimal("199.00"))
        log = OneCCatalogSyncLog.objects.filter(dry_run=False).latest("created_at")
        self.assertEqual(log.summary["cache_invalidation"]["status"], STATUS_OK)


@override_settings(CACHES=_locmem("catalog-inv-admin"), ADMIN_OTP_ENABLED=False)
class AdminAndStockInvalidationTests(TransactionTestCase):
    """Тесты 8–11: bulk-цены, bulk-активность, резерв, ProductSpec."""

    def setUp(self):
        cache.clear()
        self.admin = User.objects.create_user(
            phone="79005550202", password="pass", is_staff=True, is_superuser=True
        )
        self.admin_api = APIClient()
        self.admin_api.force_authenticate(user=self.admin)
        self.api = APIClient()
        self.cat = Category.objects.create(title="Phones", slug="adm-c")
        self.product = Product.objects.create(
            title="Phone", slug="adm-phone", price=Decimal("1000.00"), category=self.cat, is_active=True
        )

    def _list_prices(self) -> dict[str, Decimal]:
        return {p["slug"]: Decimal(str(p["price"])) for p in _items(self.api.get(PRODUCTS_URL))}

    def test_8_bulk_update_prices(self):
        self.assertEqual(self._list_prices()["adm-phone"], Decimal("1000.00"))
        before = _pv()
        resp = self.admin_api.post(
            "/api/v1/admin/products/bulk/update-prices/",
            {"product_ids": [str(self.product.pk)], "mode": "percent", "value": 10, "direction": "increase"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.json()["updated"], 1)
        self.assertEqual(_pv(), before + 1)
        self.assertEqual(self._list_prices()["adm-phone"], Decimal("1100.00"))

    def test_9_bulk_set_active(self):
        _seed_home_keys()
        self.assertIn("adm-phone", self._list_prices())
        before = _pv()
        resp = self.admin_api.post(
            "/api/v1/admin/products/bulk/set-active/",
            {"product_ids": [str(self.product.pk)], "is_active": False},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(_pv(), before + 1)
        self.assertNotIn("adm-phone", self._list_prices())
        self.assertFalse(_home_keys_present())

    def test_10_reservation_invalidates_after_commit_and_not_on_rollback(self):
        store = list(ensure_confirmed_stores().values())[0]
        Stock.objects.create(product=self.product, store=store, quantity=3)
        url = f"{PRODUCTS_URL}adm-phone/"
        self.assertEqual(self.api.get(url).json()["available_quantity_total"], 3)

        before = _pv()
        with self.assertRaises(RuntimeError):
            with transaction.atomic():
                self.assertTrue(Stock.reserve_atomic(self.product.pk, store.pk, 1))
                raise RuntimeError("checkout failed")
        self.assertEqual(_pv(), before)

        with transaction.atomic():
            self.assertTrue(Stock.reserve_atomic(self.product.pk, store.pk, 2))
            self.assertEqual(_pv(), before)
        self.assertEqual(_pv(), before + 1)
        self.assertEqual(self.api.get(url).json()["available_quantity_total"], 1)

        with transaction.atomic():
            self.assertTrue(Stock.release_at_store(self.product.pk, store.pk, 2))
        self.assertEqual(_pv(), before + 2)
        self.assertEqual(self.api.get(url).json()["available_quantity_total"], 3)

    def test_10b_failed_reservation_does_not_invalidate(self):
        store = list(ensure_confirmed_stores().values())[0]
        Stock.objects.create(product=self.product, store=store, quantity=1)
        before = _pv()
        with transaction.atomic():
            self.assertFalse(Stock.reserve_atomic(self.product.pk, store.pk, 5))
        self.assertEqual(_pv(), before)

    def test_store_deactivation_invalidates_availability(self):
        store = list(ensure_confirmed_stores().values())[0]
        Stock.objects.create(product=self.product, store=store, quantity=4)
        url = f"{PRODUCTS_URL}adm-phone/"
        self.assertEqual(self.api.get(url).json()["available_quantity_total"], 4)
        store.is_active = False
        store.save(update_fields=["is_active", "updated_at"])
        self.assertEqual(self.api.get(url).json()["available_quantity_total"], 0)

    def test_11_product_spec_change_invalidates_detail(self):
        url = f"{PRODUCTS_URL}adm-phone/"
        self.assertEqual(self.api.get(url).json()["specs"], [])
        before = _pv()
        spec = ProductSpec.objects.create(product=self.product, name="RAM", value="8 GB")
        self.assertEqual(_pv(), before + 1)
        self.assertEqual([s["value"] for s in self.api.get(url).json()["specs"]], ["8 GB"])
        spec.value = "12 GB"
        spec.save()
        self.assertEqual([s["value"] for s in self.api.get(url).json()["specs"]], ["12 GB"])
        spec.delete()
        self.assertEqual(self.api.get(url).json()["specs"], [])


@override_settings(CACHES=_locmem("catalog-inv-daily"))
class DailyCategoriesSyncInvalidationTests(TransactionTestCase):
    """Тест 12: ночная синхронизация категорий — одна инвалидация после commit."""

    def setUp(self):
        cache.clear()
        self.keep = Category.objects.create(title="Смартфоны", slug="d-keep", onec_code="D-A", is_active=True)
        self.gone = Category.objects.create(title="Планшеты", slug="d-gone", onec_code="D-B", is_active=True)
        Product.objects.create(title="Tab", slug="d-tab", price=Decimal("10"), category=self.gone, is_active=True)
        self.api = APIClient()

    def test_12_no_double_bump(self):
        from integrations.onec.categories_sync import run_daily_categories_sync

        self.assertIn("d-gone", [c["slug"] for c in _items(self.api.get(CATEGORIES_URL))])
        _seed_home_keys()
        p_before, c_before = _pv(), _cv()
        xml = (
            '<?xml version="1.0" encoding="utf-8"?><Папки>'
            '<Папка code="D-A" name="Смартфоны и гаджеты" parentCode="" />'
            "</Папки>"
        )
        with patch.object(
            catalog_analytics,
            "invalidate_home_collection_cache",
            wraps=catalog_analytics.invalidate_home_collection_cache,
        ) as home:
            res = run_daily_categories_sync(folders_xml=xml)
        self.assertTrue(res["applied"])
        self.assertEqual(res["categories_updated"], 1)  # save() → сигнал Category
        self.assertEqual(res["categories_deactivated"], 1)  # QuerySet.update → явная инвалидация
        self.assertEqual(_pv(), p_before + 1)
        self.assertEqual(_cv(), c_before + 1)
        home.assert_called_once()
        self.assertEqual(res["cache_invalidation"]["status"], STATUS_OK)
        self.assertNotIn("d-gone", [c["slug"] for c in _items(self.api.get(CATEGORIES_URL))])
        self.assertNotIn("d-tab", [p["slug"] for p in _items(self.api.get(PRODUCTS_URL))])

    def test_12b_no_changes_no_invalidation(self):
        from integrations.onec.categories_sync import run_daily_categories_sync

        p_before, c_before = _pv(), _cv()
        xml = (
            '<?xml version="1.0" encoding="utf-8"?><Папки>'
            '<Папка code="D-A" name="Смартфоны" parentCode="" />'
            '<Папка code="D-B" name="Планшеты" parentCode="" />'
            "</Папки>"
        )
        res = run_daily_categories_sync(folders_xml=xml)
        self.assertTrue(res["applied"])
        self.assertIsNone(res["cache_invalidation"])
        self.assertEqual((_pv(), _cv()), (p_before, c_before))
