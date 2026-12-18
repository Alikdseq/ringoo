"""
Тесты ежедневной синхронизации категорий (папок) из 1С (Задача №4).
"""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import patch

from django.conf import settings
from django.test import TestCase, override_settings

from apps.products.models import (
    Category,
    DEACTIVATION_SOURCE_MANUAL,
    DEACTIVATION_SOURCE_NONE,
    DEACTIVATION_SOURCE_ONEC_DAILY_CATEGORIES,
    Product,
)
from apps.products.sync_models import OneCCatalogSyncLog
from integrations.onec.categories_sync import (
    run_daily_categories_sync,
    validate_folders_snapshot,
)
from integrations.onec.client import OneCClientError
from integrations.onec.parser import OneCFolder


def _folders_xml(items: list[tuple[str, str, str]]) -> str:
    """items: list of (code, name, parent_code)."""
    rows = []
    for code, name, parent in items:
        rows.append(
            f'<Папка code="{code}" name="{name}" parentCode="{parent}" />'
        )
    return f'<?xml version="1.0" encoding="utf-8"?><Папки>{"".join(rows)}</Папки>'


def _locmem(location: str) -> dict:
    return {
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": location,
        },
        "sessions": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": f"{location}-sessions",
        },
    }


@override_settings(CACHES=_locmem("daily-categories-sync-tests"))
class TestDailyCategoriesSync(TestCase):
    def setUp(self):
        self.cat_a = Category.objects.create(
            title="Смартфоны",
            slug="smartfony",
            onec_code="CAT-A",
            is_active=True,
        )
        self.cat_b = Category.objects.create(
            title="Планшеты",
            slug="planshety",
            onec_code="CAT-B",
            is_active=True,
        )
        self.cat_c = Category.objects.create(
            title="Аксессуары",
            slug="aksessuary",
            onec_code="CAT-C",
            is_active=True,
        )
        self.prod_a = Product.objects.create(
            title="Phone A",
            slug="phone-a",
            price=Decimal("1000.00"),
            category=self.cat_a,
            is_active=True,
        )
        self.prod_b = Product.objects.create(
            title="Tablet B",
            slug="tablet-b",
            price=Decimal("2000.00"),
            category=self.cat_b,
            is_active=True,
        )
        self.prod_c = Product.objects.create(
            title="Case C",
            slug="case-c",
            price=Decimal("500.00"),
            category=self.cat_c,
            is_active=True,
        )

    def test_present_categories_remain_active(self):
        xml = _folders_xml([
            ("CAT-A", "Смартфоны", ""),
            ("CAT-B", "Планшеты", ""),
            ("CAT-C", "Аксессуары", ""),
        ])
        res = run_daily_categories_sync(folders_xml=xml)
        self.assertTrue(res["applied"])
        self.assertEqual(res["categories_deactivated"], 0)
        self.assertEqual(res["products_deactivated"], 0)
        self.cat_a.refresh_from_db()
        self.prod_a.refresh_from_db()
        self.assertTrue(self.cat_a.is_active)
        self.assertTrue(self.prod_a.is_active)

    def test_single_category_removed_deactivates_category_and_products_without_delete(self):
        xml = _folders_xml([
            ("CAT-A", "Смартфоны", ""),
            ("CAT-C", "Аксессуары", ""),
        ])
        res = run_daily_categories_sync(folders_xml=xml)
        self.assertTrue(res["applied"])
        self.assertEqual(res["categories_deactivated"], 1)
        self.assertEqual(res["products_deactivated"], 1)

        # Записи не удалены физически
        self.assertTrue(Category.objects.filter(pk=self.cat_b.pk).exists())
        self.assertTrue(Product.objects.filter(pk=self.prod_b.pk).exists())

        self.cat_b.refresh_from_db()
        self.prod_b.refresh_from_db()
        self.assertFalse(self.cat_b.is_active)
        self.assertEqual(self.cat_b.deactivation_source, DEACTIVATION_SOURCE_ONEC_DAILY_CATEGORIES)
        self.assertIsNotNone(self.cat_b.deactivated_at)
        self.assertFalse(self.prod_b.is_active)
        self.assertEqual(self.prod_b.deactivation_source, DEACTIVATION_SOURCE_ONEC_DAILY_CATEGORIES)

    def test_multiple_categories_removed(self):
        xml = _folders_xml([("CAT-A", "Смартфоны", "")])
        res = run_daily_categories_sync(folders_xml=xml)
        self.assertTrue(res["applied"])
        self.assertEqual(res["categories_deactivated"], 2)
        self.assertEqual(res["products_deactivated"], 2)

        self.cat_b.refresh_from_db()
        self.cat_c.refresh_from_db()
        self.assertFalse(self.cat_b.is_active)
        self.assertFalse(self.cat_c.is_active)

    def test_returning_category_restores_auto_deactivated_category_and_products(self):
        # 1. Отключаем CAT-B
        xml_without_b = _folders_xml([
            ("CAT-A", "Смартфоны", ""),
            ("CAT-C", "Аксессуары", ""),
        ])
        run_daily_categories_sync(folders_xml=xml_without_b)

        # 2. Возвращаем CAT-B
        xml_full = _folders_xml([
            ("CAT-A", "Смартфоны", ""),
            ("CAT-B", "Планшеты", ""),
            ("CAT-C", "Аксессуары", ""),
        ])
        res = run_daily_categories_sync(folders_xml=xml_full)
        self.assertTrue(res["applied"])
        self.assertEqual(res["categories_restored"], 1)
        self.assertEqual(res["products_restored"], 1)

        self.cat_b.refresh_from_db()
        self.prod_b.refresh_from_db()
        self.assertTrue(self.cat_b.is_active)
        self.assertEqual(self.cat_b.deactivation_source, DEACTIVATION_SOURCE_NONE)
        self.assertIsNone(self.cat_b.deactivated_at)
        self.assertTrue(self.prod_b.is_active)
        self.assertEqual(self.prod_b.deactivation_source, DEACTIVATION_SOURCE_NONE)

    def test_manual_deactivations_are_preserved(self):
        # Вручную отключённая категория и вручную отключённый товар
        manual_cat = Category.objects.create(
            title="Ручная",
            slug="manual-cat",
            onec_code="CAT-MANUAL",
            is_active=False,
            deactivation_source=DEACTIVATION_SOURCE_MANUAL,
        )
        manual_prod = Product.objects.create(
            title="Manual Off",
            slug="manual-off",
            price=Decimal("100.00"),
            category=self.cat_a,
            is_active=False,
            deactivation_source=DEACTIVATION_SOURCE_MANUAL,
        )

        xml = _folders_xml([
            ("CAT-A", "Смартфоны", ""),
            ("CAT-B", "Планшеты", ""),
            ("CAT-C", "Аксессуары", ""),
            ("CAT-MANUAL", "Ручная", ""),
        ])
        res = run_daily_categories_sync(folders_xml=xml)
        self.assertTrue(res["applied"])
        self.assertEqual(res["categories_restored"], 0)
        self.assertEqual(res["products_restored"], 0)

        manual_cat.refresh_from_db()
        manual_prod.refresh_from_db()
        self.assertFalse(manual_cat.is_active)
        self.assertEqual(manual_cat.deactivation_source, DEACTIVATION_SOURCE_MANUAL)
        self.assertFalse(manual_prod.is_active)
        self.assertEqual(manual_prod.deactivation_source, DEACTIVATION_SOURCE_MANUAL)

    def test_empty_export_blocks_and_deactivates_nothing(self):
        xml = '<?xml version="1.0" encoding="utf-8"?><Папки></Папки>'
        res = run_daily_categories_sync(folders_xml=xml)
        self.assertFalse(res["applied"])
        self.assertEqual(res["reason"], "integrity_failed")
        self.assertEqual(Category.objects.filter(is_active=True).count(), 3)
        self.assertEqual(Product.objects.filter(is_active=True).count(), 3)

    def test_connection_error_blocks_and_deactivates_nothing(self):
        class BrokenClient:
            def fetch_folders_xml(self):
                raise OneCClientError("connection refused")

        res = run_daily_categories_sync(client=BrokenClient())
        self.assertFalse(res["applied"])
        self.assertEqual(res["reason"], "fetch_error")
        self.assertEqual(Category.objects.filter(is_active=True).count(), 3)

    def test_invalid_xml_blocks_and_deactivates_nothing(self):
        res = run_daily_categories_sync(folders_xml="<Папки><Папка><code")
        self.assertFalse(res["applied"])
        self.assertEqual(res["reason"], "xml_parse_error")
        self.assertEqual(Category.objects.filter(is_active=True).count(), 3)

    def test_duplicate_onec_codes_blocks_and_deactivates_nothing(self):
        xml = _folders_xml([
            ("CAT-A", "Смартфоны", ""),
            ("CAT-A", "Смартфоны дубль", ""),
        ])
        res = run_daily_categories_sync(folders_xml=xml)
        self.assertFalse(res["applied"])
        self.assertEqual(res["reason"], "integrity_failed")
        self.assertTrue(any("duplicate_onec_code" in e for e in res["errors"]))
        self.assertEqual(Category.objects.filter(is_active=True).count(), 3)

    def test_invalid_identifiers_fail_validation(self):
        ok_empty, errs_empty = validate_folders_snapshot([OneCFolder(code="", name="X", parent_code="")])
        self.assertFalse(ok_empty)
        self.assertTrue(any("invalid_code" in e for e in errs_empty))

        ok_self, errs_self = validate_folders_snapshot([OneCFolder(code="C1", name="X", parent_code="C1")])
        self.assertFalse(ok_self)
        self.assertTrue(any("self_parent" in e for e in errs_self))

        ok_long, errs_long = validate_folders_snapshot([OneCFolder(code="X" * 65, name="X", parent_code="")])
        self.assertFalse(ok_long)
        self.assertTrue(any("invalid_code" in e for e in errs_long))

    def test_sharp_drop_in_folders_continues_with_warning(self):
        # Первый успешный запуск с 4 папками
        xml_4 = _folders_xml([
            ("CAT-A", "Смартфоны", ""),
            ("CAT-B", "Планшеты", ""),
            ("CAT-C", "Аксессуары", ""),
            ("CAT-D", "Ноутбуки", ""),
        ])
        res1 = run_daily_categories_sync(folders_xml=xml_4)
        self.assertTrue(res1["applied"])

        # Резкое уменьшение до 1 папки (-75%), но выгрузка технически корректна
        xml_1 = _folders_xml([("CAT-A", "Смартфоны", "")])
        res2 = run_daily_categories_sync(folders_xml=xml_1)
        self.assertTrue(res2["applied"])
        self.assertEqual(res2["categories_deactivated"], 3)
        self.assertTrue(len(res2["warnings"]) >= 1)
        self.assertEqual(res2["warnings"][0]["type"], "folders_count_sharp_drop")

        log = OneCCatalogSyncLog.objects.get(run_id=res2["run_id"])
        self.assertEqual(log.status, OneCCatalogSyncLog.STATUS_SUCCESS)
        self.assertEqual(log.summary["warnings"][0]["type"], "folders_count_sharp_drop")

    def test_child_folder_with_missing_parent_is_not_deactivated(self):
        child = Category.objects.create(
            title="Чехлы",
            slug="chehly",
            onec_code="CAT-CHILD",
            parent=self.cat_c,
            is_active=True,
        )
        child_prod = Product.objects.create(
            title="Chehol",
            slug="chehol",
            price=Decimal("300.00"),
            category=child,
            is_active=True,
        )
        # Родителя CAT-MISSING нет в выгрузке, но CAT-CHILD присутствует
        xml = _folders_xml([
            ("CAT-A", "Смартфоны", ""),
            ("CAT-CHILD", "Чехлы", "CAT-MISSING"),
        ])
        res = run_daily_categories_sync(folders_xml=xml)
        self.assertTrue(res["applied"])
        child.refresh_from_db()
        child_prod.refresh_from_db()
        self.assertTrue(child.is_active)
        self.assertTrue(child_prod.is_active)
        # Родитель в БД (CAT-C) отсутствует в выгрузке, но нужен активному потомку
        self.cat_c.refresh_from_db()
        self.prod_c.refresh_from_db()
        self.assertTrue(self.cat_c.is_active)
        self.assertTrue(self.prod_c.is_active)
        self.assertIn("parent_missing_kept_active", [w["type"] for w in res["warnings"]])

    def test_repeat_run_is_idempotent(self):
        xml = _folders_xml([("CAT-A", "Смартфоны", "")])
        res1 = run_daily_categories_sync(folders_xml=xml)
        self.assertEqual(res1["categories_deactivated"], 2)
        res2 = run_daily_categories_sync(folders_xml=xml)
        self.assertTrue(res2["applied"])
        self.assertEqual(res2["categories_deactivated"], 0)
        self.assertEqual(res2["products_deactivated"], 0)
        self.assertEqual(res2["categories_restored"], 0)
        self.assertEqual(res2["products_restored"], 0)

    def test_timezone_and_schedule_defaults(self):
        self.assertEqual(settings.TIME_ZONE, "Europe/Moscow")
        self.assertEqual(settings.CELERY_TIMEZONE, "Europe/Moscow")
        # По умолчанию feature flag выключен
        self.assertFalse(getattr(settings, "ONE_C_CATEGORIES_SYNC_ENABLED", False))
        # Проверка самой задачи
        from apps.products.tasks import scheduled_onec_categories_sync_task

        with patch(
            "integrations.onec.categories_sync.run_daily_categories_sync",
            return_value={"applied": True},
        ) as mock_run:
            out = scheduled_onec_categories_sync_task()
            self.assertEqual(out, {"applied": True})
            mock_run.assert_called_once()

    # --- Иерархия ---

    def _make_parent_with_child(self):
        parent = Category.objects.create(
            title="Электроника", slug="elektronika", onec_code="CAT-P", is_active=True
        )
        child = Category.objects.create(
            title="Наушники", slug="naushniki", onec_code="CAT-K", parent=parent, is_active=True
        )
        parent_prod = Product.objects.create(
            title="Parent item", slug="parent-item", price=Decimal("10.00"),
            category=parent, is_active=True,
        )
        child_prod = Product.objects.create(
            title="Child item", slug="child-item", price=Decimal("20.00"),
            category=child, is_active=True,
        )
        return parent, child, parent_prod, child_prod

    def test_missing_parent_kept_active_and_child_reachable_via_api(self):
        from django.core.cache import cache
        from rest_framework.test import APIClient

        parent, child, parent_prod, child_prod = self._make_parent_with_child()
        xml = _folders_xml([
            ("CAT-A", "Смартфоны", ""),
            ("CAT-K", "Наушники", "CAT-P"),
        ])
        res = run_daily_categories_sync(folders_xml=xml)
        self.assertTrue(res["applied"])

        parent.refresh_from_db()
        parent_prod.refresh_from_db()
        child.refresh_from_db()
        self.assertTrue(parent.is_active)
        self.assertTrue(parent_prod.is_active)
        self.assertTrue(child.is_active)
        self.assertEqual(child.parent_id, parent.pk)
        kept = [w for w in res["warnings"] if w["type"] == "parent_missing_kept_active"]
        self.assertEqual(len(kept), 1)
        self.assertIn("CAT-P", kept[0]["codes"])
        # CAT-B / CAT-C отсутствуют и не являются предками — отключены
        self.assertEqual(res["categories_deactivated"], 2)

        cache.clear()
        api = APIClient()
        roots = api.get("/api/v1/products/categories/", {"roots": "1"})
        self.assertEqual(roots.status_code, 200, roots.content)
        self.assertIn(parent.slug, [c["slug"] for c in _items(roots.data)])
        children = api.get("/api/v1/products/categories/", {"parent": parent.slug})
        self.assertEqual(children.status_code, 200, children.content)
        self.assertEqual([c["slug"] for c in _items(children.data)], [child.slug])

    def test_auto_deactivated_parent_restored_when_child_returns(self):
        parent, child, parent_prod, child_prod = self._make_parent_with_child()
        run_daily_categories_sync(folders_xml=_folders_xml([("CAT-A", "Смартфоны", "")]))
        parent.refresh_from_db()
        child.refresh_from_db()
        self.assertFalse(parent.is_active)
        self.assertFalse(child.is_active)

        res = run_daily_categories_sync(folders_xml=_folders_xml([
            ("CAT-A", "Смартфоны", ""),
            ("CAT-K", "Наушники", "CAT-P"),
        ]))
        self.assertTrue(res["applied"])
        parent.refresh_from_db()
        child.refresh_from_db()
        parent_prod.refresh_from_db()
        child_prod.refresh_from_db()
        self.assertTrue(parent.is_active)
        self.assertTrue(child.is_active)
        self.assertTrue(parent_prod.is_active)
        self.assertTrue(child_prod.is_active)
        self.assertEqual(parent.deactivation_source, DEACTIVATION_SOURCE_NONE)

    def test_manually_disabled_parent_not_restored_for_child(self):
        parent, child, _parent_prod, _child_prod = self._make_parent_with_child()
        Category.objects.filter(pk=parent.pk).update(
            is_active=False, deactivation_source=DEACTIVATION_SOURCE_MANUAL
        )
        run_daily_categories_sync(folders_xml=_folders_xml([
            ("CAT-A", "Смартфоны", ""),
            ("CAT-K", "Наушники", "CAT-P"),
        ]))
        parent.refresh_from_db()
        self.assertFalse(parent.is_active)
        self.assertEqual(parent.deactivation_source, DEACTIVATION_SOURCE_MANUAL)

    def test_parent_cycle_blocks_sync(self):
        ok, errors = validate_folders_snapshot([
            OneCFolder(code="X1", name="X1", parent_code="X2"),
            OneCFolder(code="X2", name="X2", parent_code="X3"),
            OneCFolder(code="X3", name="X3", parent_code="X1"),
            OneCFolder(code="X4", name="X4", parent_code="X1"),
        ])
        self.assertFalse(ok)
        cycle_errors = [e for e in errors if e.startswith("parent_cycle")]
        self.assertEqual(len(cycle_errors), 1)
        self.assertIn("X1", cycle_errors[0])
        self.assertNotIn("X4", cycle_errors[0])

        res = run_daily_categories_sync(folders_xml=_folders_xml([
            ("CAT-A", "Смартфоны", "CAT-B"),
            ("CAT-B", "Планшеты", "CAT-A"),
        ]))
        self.assertFalse(res["applied"])
        self.assertEqual(res["reason"], "integrity_failed")
        self.assertEqual(Category.objects.filter(is_active=True).count(), 3)

    # --- Папки без названия ---

    def test_nameless_folder_keeps_existing_and_skips_new(self):
        res = run_daily_categories_sync(folders_xml=_folders_xml([
            ("CAT-A", "Смартфоны", ""),
            ("CAT-B", "", ""),
            ("CAT-NEW", "", ""),
        ]))
        self.assertTrue(res["applied"])
        self.cat_b.refresh_from_db()
        self.prod_b.refresh_from_db()
        self.assertTrue(self.cat_b.is_active)
        self.assertEqual(self.cat_b.title, "Планшеты")
        self.assertTrue(self.prod_b.is_active)
        self.assertFalse(Category.objects.filter(onec_code="CAT-NEW").exists())
        self.assertEqual(res["categories_deactivated"], 1)  # только CAT-C
        nameless = [w for w in res["warnings"] if w["type"] == "folder_missing_name"]
        self.assertEqual(nameless[0]["codes"], ["CAT-B", "CAT-NEW"])
        self.assertEqual(res["folders_without_name"], 2)


def _items(data):
    return data["results"] if isinstance(data, dict) and "results" in data else data


@override_settings(CACHES=_locmem("daily-categories-sync-reliability"))
class TestDailyCategoriesSyncReliability(TestCase):
    def setUp(self):
        from django.core.cache import cache

        cache.clear()
        self.cat_a = Category.objects.create(
            title="Смартфоны", slug="smartfony", onec_code="CAT-A", is_active=True
        )
        self.cat_b = Category.objects.create(
            title="Планшеты", slug="planshety", onec_code="CAT-B", is_active=True
        )
        self.xml_changes = _folders_xml([
            ("CAT-A", "Смартфоны NEW", ""),
            ("CAT-NEW", "Новая", ""),
        ])

    def _assert_locks_free(self):
        from django.core.cache import cache

        from integrations.onec.catalog_sync import APPLY_LOCK_CACHE_KEY, SCHEDULED_SYNC_LOCK_KEY

        self.assertIsNone(cache.get(APPLY_LOCK_CACHE_KEY))
        self.assertIsNone(cache.get(SCHEDULED_SYNC_LOCK_KEY))

    def test_unexpected_exception_rolls_back_finalizes_log_and_frees_locks(self):
        with patch(
            "integrations.onec.categories_sync._protected_missing_ancestor_ids",
            side_effect=RuntimeError("boom mid-apply"),
        ):
            with self.assertRaisesMessage(RuntimeError, "boom mid-apply"):
                run_daily_categories_sync(folders_xml=self.xml_changes)

        self.cat_a.refresh_from_db()
        self.cat_b.refresh_from_db()
        self.assertEqual(self.cat_a.title, "Смартфоны")
        self.assertTrue(self.cat_b.is_active)
        self.assertFalse(Category.objects.filter(onec_code="CAT-NEW").exists())

        log = OneCCatalogSyncLog.objects.get(sync_type=OneCCatalogSyncLog.TYPE_CATEGORIES)
        self.assertEqual(log.status, OneCCatalogSyncLog.STATUS_FAILED)
        self.assertEqual(log.summary["reason"], "apply_error")
        self.assertIsNotNone(log.finished_at)
        self.assertIn("boom mid-apply", log.error_messages[0])
        self._assert_locks_free()

        res = run_daily_categories_sync(folders_xml=self.xml_changes)
        self.assertTrue(res["applied"])

    def test_log_write_failure_does_not_mask_original_error(self):
        from django.db import DatabaseError

        log_filter_patch = patch.object(
            OneCCatalogSyncLog.objects, "filter", side_effect=DatabaseError("log down")
        )

        def explode(_codes):
            log_filter_patch.start()
            raise RuntimeError("original failure")

        self.addCleanup(patch.stopall)
        with patch(
            "integrations.onec.categories_sync._protected_missing_ancestor_ids",
            side_effect=explode,
        ):
            with self.assertRaisesMessage(RuntimeError, "original failure"):
                run_daily_categories_sync(folders_xml=self.xml_changes)
        patch.stopall()
        self._assert_locks_free()

    def test_record_apply_error_does_not_touch_finalized_log(self):
        from integrations.onec.categories_sync import _record_apply_error

        res = run_daily_categories_sync(folders_xml=self.xml_changes)
        log = OneCCatalogSyncLog.objects.get(run_id=res["run_id"])
        self.assertEqual(log.status, OneCCatalogSyncLog.STATUS_SUCCESS)
        _record_apply_error(log, 0.0, RuntimeError("late"))
        log.refresh_from_db()
        self.assertEqual(log.status, OneCCatalogSyncLog.STATUS_SUCCESS)
        self.assertNotEqual(log.summary.get("reason"), "apply_error")

    # --- Координация с почасовой синхронизацией ---

    def test_skipped_when_scheduled_lock_held(self):
        from django.core.cache import cache

        from integrations.onec.catalog_sync import SCHEDULED_SYNC_LOCK_KEY

        cache.add(SCHEDULED_SYNC_LOCK_KEY, "hourly-token", timeout=60)
        res = run_daily_categories_sync(folders_xml=self.xml_changes)
        self.assertFalse(res["applied"])
        self.assertTrue(res["skipped"])
        self.assertEqual(res["reason"], "scheduled_lock")
        self.assertEqual(cache.get(SCHEDULED_SYNC_LOCK_KEY), "hourly-token")
        self.cat_a.refresh_from_db()
        self.assertEqual(self.cat_a.title, "Смартфоны")
        log = OneCCatalogSyncLog.objects.get(run_id=res["run_id"])
        self.assertEqual(log.status, OneCCatalogSyncLog.STATUS_FAILED)
        self.assertEqual(log.summary["reason"], "scheduled_lock")

    def test_skipped_when_apply_lock_held_and_scheduled_lock_released(self):
        from django.core.cache import cache

        from integrations.onec.catalog_sync import APPLY_LOCK_CACHE_KEY, SCHEDULED_SYNC_LOCK_KEY

        cache.add(APPLY_LOCK_CACHE_KEY, "manual-apply", timeout=60)
        res = run_daily_categories_sync(folders_xml=self.xml_changes)
        self.assertFalse(res["applied"])
        self.assertEqual(res["reason"], "catalog_lock")
        self.assertEqual(cache.get(APPLY_LOCK_CACHE_KEY), "manual-apply")
        self.assertIsNone(cache.get(SCHEDULED_SYNC_LOCK_KEY))
        self.cat_b.refresh_from_db()
        self.assertTrue(self.cat_b.is_active)

    def test_daily_skipped_between_hourly_dry_run_and_apply(self):
        from integrations.onec.catalog_sync import run_scheduled_catalog_sync

        seen = {}

        def fake_dry_run(**kwargs):
            seen["daily"] = run_daily_categories_sync(folders_xml=self.xml_changes)
            return {"status": "failed", "plan_id": None}

        with patch(
            "integrations.onec.catalog_sync.run_catalog_import", side_effect=fake_dry_run
        ):
            run_scheduled_catalog_sync()
        self.assertEqual(seen["daily"]["reason"], "scheduled_lock")
        self.assertFalse(seen["daily"]["applied"])
        self._assert_locks_free()

    def test_hourly_skipped_while_daily_running(self):
        from integrations.onec.catalog_sync import run_scheduled_catalog_sync

        seen = {}
        xml = self.xml_changes

        class Client:
            def fetch_folders_xml(self_inner):
                seen["hourly"] = run_scheduled_catalog_sync()
                return xml

        res = run_daily_categories_sync(client=Client())
        self.assertTrue(res["applied"])
        self.assertEqual(seen["hourly"]["reason"], "scheduled_lock")
        self.assertFalse(seen["hourly"]["applied"])
        self._assert_locks_free()


@override_settings(ADMIN_OTP_ENABLED=False, CACHES=_locmem("daily-categories-sync-manual"))
class TestManualActivationSourceVsDailySync(TestCase):
    """Ночное отключение → ручное включение → ручное отключение → ночь не восстанавливает."""

    XML_WITHOUT_B = _folders_xml([("CAT-A", "Смартфоны", "")])
    XML_WITH_B = _folders_xml([("CAT-A", "Смартфоны", ""), ("CAT-B", "Планшеты", "")])

    def setUp(self):
        from django.contrib.auth import get_user_model
        from django.core.cache import cache
        from rest_framework.test import APIClient

        cache.clear()
        self.admin = get_user_model().objects.create_user(
            phone="79005550001", password="pass", is_staff=True, is_superuser=True
        )
        self.api = APIClient()
        self.api.force_authenticate(user=self.admin)
        self.cat_a = Category.objects.create(
            title="Смартфоны", slug="smartfony", onec_code="CAT-A", is_active=True
        )
        self.cat_b = Category.objects.create(
            title="Планшеты", slug="planshety", onec_code="CAT-B", is_active=True
        )
        self.prod_a = Product.objects.create(
            title="Phone", slug="phone", price=Decimal("10.00"), category=self.cat_a, is_active=True
        )

    def _auto_off(self, obj):
        type(obj).objects.filter(pk=obj.pk).update(
            is_active=False,
            deactivation_source=DEACTIVATION_SOURCE_ONEC_DAILY_CATEGORIES,
        )
        obj.refresh_from_db()

    def _assert_manual_off(self, obj):
        obj.refresh_from_db()
        self.assertFalse(obj.is_active)
        self.assertEqual(obj.deactivation_source, DEACTIVATION_SOURCE_MANUAL)
        self.assertIsNotNone(obj.deactivated_at)

    def _assert_manual_on(self, obj):
        obj.refresh_from_db()
        self.assertTrue(obj.is_active)
        self.assertEqual(obj.deactivation_source, DEACTIVATION_SOURCE_NONE)
        self.assertIsNone(obj.deactivated_at)

    def test_product_admin_api_patch_cycle(self):
        self._auto_off(self.prod_a)
        url = f"/api/v1/admin/products/{self.prod_a.pk}/patch/"
        r_on = self.api.patch(url, {"is_active": True}, format="json")
        self.assertEqual(r_on.status_code, 200, r_on.content)
        self._assert_manual_on(self.prod_a)
        r_off = self.api.patch(url, {"is_active": False}, format="json")
        self.assertEqual(r_off.status_code, 200, r_off.content)
        self._assert_manual_off(self.prod_a)

        res = run_daily_categories_sync(folders_xml=self.XML_WITH_B)
        self.assertTrue(res["applied"])
        self.assertEqual(res["products_restored"], 0)
        self._assert_manual_off(self.prod_a)

    def test_product_admin_api_patch_without_is_active_keeps_source(self):
        self._auto_off(self.prod_a)
        url = f"/api/v1/admin/products/{self.prod_a.pk}/patch/"
        r = self.api.patch(url, {"is_active": False, "description": "x"}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        self.prod_a.refresh_from_db()
        self.assertEqual(self.prod_a.deactivation_source, DEACTIVATION_SOURCE_ONEC_DAILY_CATEGORIES)

    def test_product_bulk_set_active_cycle(self):
        self._auto_off(self.prod_a)
        url = "/api/v1/admin/products/bulk/set-active/"
        ids = [str(self.prod_a.pk)]
        r_on = self.api.post(url, {"product_ids": ids, "is_active": True}, format="json")
        self.assertEqual(r_on.data["updated"], 1)
        self._assert_manual_on(self.prod_a)
        r_off = self.api.post(url, {"product_ids": ids, "is_active": False}, format="json")
        self.assertEqual(r_off.data["updated"], 1)
        self._assert_manual_off(self.prod_a)

        run_daily_categories_sync(folders_xml=self.XML_WITH_B)
        self._assert_manual_off(self.prod_a)

    def test_product_django_admin_save_model_cycle(self):
        from django.contrib import admin as dj_admin
        from django.test import RequestFactory

        from apps.products.admin import ProductAdmin

        self._auto_off(self.prod_a)
        ma = ProductAdmin(Product, dj_admin.site)
        request = RequestFactory().post("/")
        request.user = self.admin

        class _Form:
            changed_data = ["is_active"]

        obj = Product.objects.get(pk=self.prod_a.pk)
        obj.is_active = True
        ma.save_model(request, obj, _Form(), change=True)
        self._assert_manual_on(self.prod_a)

        obj = Product.objects.get(pk=self.prod_a.pk)
        obj.is_active = False
        ma.save_model(request, obj, _Form(), change=True)
        self._assert_manual_off(self.prod_a)

        run_daily_categories_sync(folders_xml=self.XML_WITH_B)
        self._assert_manual_off(self.prod_a)

    def test_category_admin_api_patch_cycle(self):
        res1 = run_daily_categories_sync(folders_xml=self.XML_WITHOUT_B)
        self.assertEqual(res1["categories_deactivated"], 1)
        self.cat_b.refresh_from_db()
        self.assertEqual(self.cat_b.deactivation_source, DEACTIVATION_SOURCE_ONEC_DAILY_CATEGORIES)

        url = f"/api/v1/admin/products/categories/{self.cat_b.pk}/patch/"
        r_on = self.api.patch(url, {"is_active": True}, format="json")
        self.assertEqual(r_on.status_code, 200, r_on.content)
        self._assert_manual_on(self.cat_b)
        r_off = self.api.patch(url, {"is_active": False}, format="json")
        self.assertEqual(r_off.status_code, 200, r_off.content)
        self._assert_manual_off(self.cat_b)

        res2 = run_daily_categories_sync(folders_xml=self.XML_WITH_B)
        self.assertEqual(res2["categories_restored"], 0)
        self._assert_manual_off(self.cat_b)

    def test_category_django_admin_list_editable_cycle(self):
        from django.contrib import admin as dj_admin
        from django.test import RequestFactory

        from apps.products.admin import CategoryAdmin

        run_daily_categories_sync(folders_xml=self.XML_WITHOUT_B)
        ma = CategoryAdmin(Category, dj_admin.site)
        request = RequestFactory().post("/")
        request.user = self.admin
        FormSet = ma.get_changelist_formset(request)

        def submit(is_active: bool):
            instance = Category.objects.get(pk=self.cat_b.pk)
            data = {
                "form-TOTAL_FORMS": "1",
                "form-INITIAL_FORMS": "1",
                "form-MIN_NUM_FORMS": "0",
                "form-MAX_NUM_FORMS": "1000",
                "form-0-id": str(instance.pk),
                "form-0-sort_order": str(instance.sort_order),
            }
            if is_active:
                data["form-0-is_active"] = "on"
            formset = FormSet(data=data, queryset=Category.objects.filter(pk=instance.pk))
            self.assertTrue(formset.is_valid(), formset.errors)
            form = formset.forms[0]
            self.assertIn("is_active", form.changed_data)
            obj = ma.save_form(request, form, change=True)
            ma.save_model(request, obj, form, change=True)

        submit(True)
        self._assert_manual_on(self.cat_b)
        submit(False)
        self._assert_manual_off(self.cat_b)

        run_daily_categories_sync(folders_xml=self.XML_WITH_B)
        self._assert_manual_off(self.cat_b)


@override_settings(CACHES=_locmem("daily-categories-reaper"))
class TestStaleRunningReaper(TestCase):
    def _log(self, sync_type: str, *, minutes_ago: int, run_id: str) -> OneCCatalogSyncLog:
        from datetime import timedelta

        from django.utils import timezone

        return OneCCatalogSyncLog.objects.create(
            run_id=run_id,
            sync_type=sync_type,
            status=OneCCatalogSyncLog.STATUS_RUNNING,
            dry_run=False,
            started_at=timezone.now() - timedelta(minutes=minutes_ago),
        )

    def _make_logs(self):
        from integrations.onec.catalog_sync import STALE_RUNNING_MINUTES

        old = STALE_RUNNING_MINUTES + 5
        fresh = 5
        return {
            "catalog_old": self._log(OneCCatalogSyncLog.TYPE_CATALOG, minutes_ago=old, run_id="cat-old"),
            "catalog_fresh": self._log(OneCCatalogSyncLog.TYPE_CATALOG, minutes_ago=fresh, run_id="cat-fresh"),
            "categories_old": self._log(
                OneCCatalogSyncLog.TYPE_CATEGORIES, minutes_ago=old, run_id="cats-old"
            ),
            "categories_fresh": self._log(
                OneCCatalogSyncLog.TYPE_CATEGORIES, minutes_ago=fresh, run_id="cats-fresh"
            ),
        }

    def test_reaper_handles_old_and_fresh_records_of_both_types(self):
        from integrations.onec.catalog_sync import reap_stale_running_applies

        logs = self._make_logs()
        self.assertEqual(reap_stale_running_applies(), 2)
        for key in ("catalog_old", "categories_old"):
            log = logs[key]
            log.refresh_from_db()
            self.assertEqual(log.status, OneCCatalogSyncLog.STATUS_FAILED, key)
            self.assertEqual(log.summary["reason"], "stale_running", key)
            self.assertIsNotNone(log.finished_at)
            self.assertEqual(log.error_messages[-1]["type"], "stale_running")
        for key in ("catalog_fresh", "categories_fresh"):
            log = logs[key]
            log.refresh_from_db()
            self.assertEqual(log.status, OneCCatalogSyncLog.STATUS_RUNNING, key)
            self.assertIsNone(log.finished_at)

    def test_daily_sync_runs_reaper_before_locks(self):
        logs = self._make_logs()
        res = run_daily_categories_sync(folders_xml=_folders_xml([("CAT-X", "X", "")]))
        self.assertTrue(res["applied"])
        logs["categories_old"].refresh_from_db()
        logs["categories_fresh"].refresh_from_db()
        self.assertEqual(logs["categories_old"].status, OneCCatalogSyncLog.STATUS_FAILED)
        self.assertEqual(logs["categories_fresh"].status, OneCCatalogSyncLog.STATUS_RUNNING)

    def test_running_categories_log_does_not_block_hourly_apply(self):
        from integrations.onec.catalog_sync import _running_apply_in_db, has_running_apply

        self._log(OneCCatalogSyncLog.TYPE_CATEGORIES, minutes_ago=1, run_id="cats-now")
        self.assertFalse(has_running_apply())
        self.assertFalse(_running_apply_in_db())


class TestHourlyApplyKeepsDeactivationSource(TestCase):
    def test_hourly_full_snapshot_apply_does_not_touch_deactivation_fields(self):
        from integrations.onec.importer import (
            ImportMode,
            SnapshotPolicy,
            plan_catalog_import_from_xml_strings,
        )
        from tests.onec_plan_apply_helpers import persist_and_apply_for_tests
        from tests.onec_test_utils import ensure_confirmed_stores
        from tests.test_onec_full_snapshot_hourly import FOLDERS, _rows_for_all_warehouses, _xml

        ensure_confirmed_stores()
        cat = Category.objects.create(
            title="Phones", slug="hourly-c", onec_code="F1", is_active=False,
            deactivation_source=DEACTIVATION_SOURCE_ONEC_DAILY_CATEGORIES,
        )
        auto_prod = Product.objects.create(
            title="Anchor", slug="hourly-anchor", sku="N-ANCHOR", onec_code="N-ANCHOR",
            price=Decimal("100.00"), category=cat, is_active=False,
            deactivation_source=DEACTIVATION_SOURCE_ONEC_DAILY_CATEGORIES,
        )
        cat_before = Category.objects.values("is_active", "deactivation_source", "deactivated_at").get(pk=cat.pk)
        prod_before = Product.objects.values("is_active", "deactivation_source", "deactivated_at").get(
            pk=auto_prod.pk
        )

        plan = plan_catalog_import_from_xml_strings(
            FOLDERS,
            _xml(*_rows_for_all_warehouses("N-ANCHOR")),
            mode=ImportMode.APPLY,
            snapshot_policy=SnapshotPolicy.FULL_SNAPSHOT.value,
        )
        self.assertTrue(plan.apply_allowed, plan.apply_blockers)
        persist_and_apply_for_tests(plan)

        self.assertEqual(
            Category.objects.values("is_active", "deactivation_source", "deactivated_at").get(pk=cat.pk),
            cat_before,
        )
        self.assertEqual(
            Product.objects.values("is_active", "deactivation_source", "deactivated_at").get(pk=auto_prod.pk),
            prod_before,
        )
