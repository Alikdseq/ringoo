"""Автоматический DRY-RUN + условный APPLY каталога из Celery Beat."""

from __future__ import annotations

import copy
import threading
import time
import uuid
from datetime import timedelta
from unittest.mock import patch

from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.products.models import Category, Product
from apps.products.sync_models import OneCCatalogImportPlan
from apps.stores.models import Stock, Store
from integrations.onec.catalog_sync import (
    SCHEDULED_SYNC_LOCK_KEY,
    _try_acquire_scheduled_lock,
    run_scheduled_catalog_sync,
)
from integrations.onec.importer import StockAction
from integrations.onec.plan_store import persist_plan_after_dry_run
from tests.test_r46_plan_store import _full_snapshot_plan, _sample_plan

LOCMEM = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "scheduled-catalog-sync",
    }
}


def _safe_plan(**overrides):
    plan = _sample_plan(
        stocks=[],
        warehouses=[],
        stocks_to_zero=[],
        issues=[],
        apply_blockers=[],
    )
    for key, value in overrides.items():
        setattr(plan, key, value)
    return plan


def _success_payload(row, **summary_overrides):
    summary = {
        "plan_id": str(row.plan_id),
        "plan_checksum": row.checksum,
        "snapshot_policy": row.snapshot_policy,
        "warnings_count": 0,
        "errors_count": 0,
        "blockers_count": 0,
        "apply_blockers": 0,
        "anomalies_count": 0,
        "planned_stocks_to_zero": 0,
        "stocks_to_zero": 0,
        "apply_allowed": True,
    }
    summary.update(summary_overrides)
    return {
        "status": "success",
        "errors_count": summary["errors_count"],
        "warnings_count": summary["warnings_count"],
        "anomalies_count": summary["anomalies_count"],
        "plan_id": str(row.plan_id),
        "plan_checksum": row.checksum,
        "summary": summary,
    }


@override_settings(CACHES=LOCMEM)
class ScheduledCatalogSyncTests(TestCase):
    def setUp(self):
        super().setUp()
        cache.clear()

    def _run_with_dry_run(self, payload):
        from integrations.onec import catalog_sync

        real = catalog_sync.run_catalog_import
        apply_calls = []

        def side_effect(**kwargs):
            if kwargs.get("dry_run", True):
                return payload
            apply_calls.append(kwargs)
            return real(**kwargs)

        with patch("integrations.onec.catalog_sync.run_catalog_import", side_effect=side_effect):
            result = run_scheduled_catalog_sync()
        return result, apply_calls

    def test_present_only_dry_run_then_apply(self):
        row = persist_plan_after_dry_run(_safe_plan())
        result, apply_calls = self._run_with_dry_run(_success_payload(row))

        self.assertTrue(result["applied"])
        self.assertFalse(result["skipped"])
        self.assertEqual(len(apply_calls), 1)
        self.assertEqual(apply_calls[0]["plan_id"], str(row.plan_id))
        self.assertFalse(apply_calls[0]["full_snapshot_acknowledged"])
        self.assertFalse(apply_calls[0]["from_api"])
        row.refresh_from_db()
        self.assertEqual(row.status, OneCCatalogImportPlan.STATUS_APPLIED)
        self.assertTrue(Product.objects.filter(onec_code="N1").exists())

    def test_full_snapshot_skips_apply(self):
        row = persist_plan_after_dry_run(_full_snapshot_plan())
        result, apply_calls = self._run_with_dry_run(
            _success_payload(row, snapshot_policy=row.snapshot_policy)
        )
        self.assertEqual(result["reason"], "snapshot_policy")
        self.assertFalse(result["applied"])
        self.assertEqual(apply_calls, [])
        row.refresh_from_db()
        self.assertEqual(row.status, OneCCatalogImportPlan.STATUS_READY)

    def test_warnings_skip_apply(self):
        row = persist_plan_after_dry_run(
            _safe_plan(issues=[{"type": "product_missing_price", "onec_code": "N1"}])
        )
        result, apply_calls = self._run_with_dry_run(
            _success_payload(row, warnings_count=1)
        )
        self.assertEqual(result["reason"], "warnings")
        self.assertEqual(apply_calls, [])
        row.refresh_from_db()
        self.assertEqual(row.status, OneCCatalogImportPlan.STATUS_READY)

    def test_errors_skip_apply(self):
        row = persist_plan_after_dry_run(
            _safe_plan(issues=[{"type": "boom", "severity": True, "onec_code": "N1"}])
        )
        result, apply_calls = self._run_with_dry_run(
            _success_payload(row, errors_count=1)
        )
        self.assertEqual(result["reason"], "errors")
        self.assertEqual(apply_calls, [])
        row.refresh_from_db()
        self.assertEqual(row.status, OneCCatalogImportPlan.STATUS_READY)

    def test_anomalies_skip_apply(self):
        row = persist_plan_after_dry_run(_safe_plan())
        category = Category.objects.create(title="Phones", slug="phones-live", is_active=True)
        product = Product.objects.create(
            title="Live",
            slug="live-phone",
            sku="LIVE-1",
            onec_code="LIVE-1",
            category=category,
            price="10.00",
            is_active=True,
        )
        store = Store.objects.create(
            name="Центр",
            slug="center-live",
            address="ул. 1",
            city="Москва",
            is_active=True,
        )
        Stock.objects.create(product=product, store=store, quantity=1, reserved_quantity=3)
        result, apply_calls = self._run_with_dry_run(_success_payload(row))
        self.assertEqual(result["reason"], "anomalies")
        self.assertEqual(apply_calls, [])
        row.refresh_from_db()
        self.assertEqual(row.status, OneCCatalogImportPlan.STATUS_READY)

    def test_blockers_skip_apply(self):
        row = persist_plan_after_dry_run(
            _safe_plan(apply_blockers=[{"type": "unknown_warehouse", "message": "wh"}])
        )
        result, apply_calls = self._run_with_dry_run(
            _success_payload(row, blockers_count=1, apply_blockers=1, apply_allowed=False)
        )
        self.assertEqual(result["reason"], "blockers")
        self.assertEqual(apply_calls, [])
        row.refresh_from_db()
        self.assertEqual(row.status, OneCCatalogImportPlan.STATUS_READY)

    def test_stocks_to_zero_skip_apply(self):
        row = persist_plan_after_dry_run(
            _safe_plan(
                stocks_to_zero=[
                    StockAction(
                        onec_code="N1",
                        sklad="Retail",
                        sklad_id="wh-1",
                        quantity="0",
                        quantity_status="zeroed",
                        action="zero",
                    )
                ]
            )
        )
        result, apply_calls = self._run_with_dry_run(
            _success_payload(row, planned_stocks_to_zero=1, stocks_to_zero=1)
        )
        self.assertEqual(result["reason"], "stocks_to_zero")
        self.assertEqual(apply_calls, [])
        row.refresh_from_db()
        self.assertEqual(row.status, OneCCatalogImportPlan.STATUS_READY)

    def test_failed_dry_run_does_not_apply(self):
        result, apply_calls = self._run_with_dry_run(
            {"status": "failed", "errors_count": 1, "summary": {"stop_reason": "down"}}
        )
        self.assertEqual(result["reason"], "dry_run_failed")
        self.assertFalse(result["applied"])
        self.assertEqual(apply_calls, [])

    def test_missing_plan_does_not_apply(self):
        result, apply_calls = self._run_with_dry_run(
            {
                "status": "success",
                "plan_id": str(uuid.uuid4()),
                "errors_count": 0,
                "warnings_count": 0,
                "anomalies_count": 0,
                "summary": {"snapshot_policy": "present_only"},
            }
        )
        self.assertEqual(result["reason"], "plan_missing")
        self.assertEqual(apply_calls, [])

    def test_expired_plan_does_not_apply(self):
        row = persist_plan_after_dry_run(_safe_plan())
        row.expires_at = timezone.now() - timedelta(minutes=1)
        row.save(update_fields=["expires_at"])
        result, apply_calls = self._run_with_dry_run(_success_payload(row))
        self.assertEqual(result["reason"], "plan_expired")
        self.assertEqual(apply_calls, [])
        row.refresh_from_db()
        self.assertEqual(row.status, OneCCatalogImportPlan.STATUS_READY)

    def test_second_run_does_not_reapply_same_plan(self):
        row = persist_plan_after_dry_run(_safe_plan())
        payload = _success_payload(row)
        first, first_calls = self._run_with_dry_run(payload)
        second, second_calls = self._run_with_dry_run(payload)
        self.assertTrue(first["applied"])
        self.assertEqual(len(first_calls), 1)
        self.assertEqual(second["reason"], "plan_not_ready")
        self.assertEqual(second_calls, [])
        self.assertEqual(Product.objects.filter(onec_code="N1").count(), 1)

    def test_checksum_mismatch_skips_apply(self):
        row = persist_plan_after_dry_run(_safe_plan())
        payload = copy.deepcopy(row.canonical_payload)
        payload["products"][0]["price"] = "99.99"
        row.canonical_payload = payload
        row.save(update_fields=["canonical_payload"])
        result, apply_calls = self._run_with_dry_run(_success_payload(row))
        self.assertEqual(result["reason"], "checksum_mismatch")
        self.assertEqual(apply_calls, [])
        row.refresh_from_db()
        self.assertEqual(row.status, OneCCatalogImportPlan.STATUS_READY)

    @override_settings(CACHES=LOCMEM)
    def test_parallel_tasks_do_not_overlap(self):
        cache.clear()
        entered = []
        barrier = threading.Barrier(2)

        def slow_import(**kwargs):
            entered.append(kwargs.get("dry_run"))
            time.sleep(0.4)
            return {"status": "failed", "errors_count": 1, "summary": {}}

        def worker(bucket):
            barrier.wait()
            bucket.append(run_scheduled_catalog_sync())

        results = []
        other = []
        with (
            patch(
                "integrations.onec.catalog_sync.run_catalog_import",
                side_effect=slow_import,
            ),
            patch(
                "integrations.onec.importer.diagnose_reserved_over_quantity",
                return_value={"anomaly_count": 0},
            ),
        ):
            first = threading.Thread(target=worker, args=(results,))
            second = threading.Thread(target=worker, args=(other,))
            first.start()
            second.start()
            first.join()
            second.join()

        combined = results + other
        reasons = sorted(item["reason"] or "" for item in combined)
        self.assertEqual(reasons, ["dry_run_failed", "scheduled_lock"])
        self.assertEqual(entered, [True])
        self.assertFalse(any(item["applied"] for item in combined))
        self.assertIsNone(cache.get(SCHEDULED_SYNC_LOCK_KEY))

    def test_unreliable_cache_refuses_lock_and_skips_import(self):
        with (
            patch(
                "integrations.onec.catalog_sync._cache_persists_locks",
                return_value=False,
            ),
            patch("integrations.onec.catalog_sync.run_catalog_import") as dry,
        ):
            self.assertFalse(_try_acquire_scheduled_lock("token-down"))
            result = run_scheduled_catalog_sync()
        dry.assert_not_called()
        self.assertTrue(result["skipped"])
        self.assertFalse(result["applied"])
        self.assertEqual(result["reason"], "scheduled_lock")

    def test_cache_add_exception_refuses_start(self):
        with (
            patch(
                "integrations.onec.catalog_sync._cache_persists_locks",
                return_value=True,
            ),
            patch(
                "integrations.onec.catalog_sync.cache.add",
                side_effect=ConnectionError("redis down"),
            ),
            patch("integrations.onec.catalog_sync.run_catalog_import") as dry,
        ):
            self.assertFalse(_try_acquire_scheduled_lock("token-exc"))
            result = run_scheduled_catalog_sync()
        dry.assert_not_called()
        self.assertEqual(result["reason"], "scheduled_lock")
        self.assertFalse(result["applied"])

    def test_diagnose_exception_does_not_apply(self):
        row = persist_plan_after_dry_run(_safe_plan())
        payload = _success_payload(row)
        apply_calls = []

        def side_effect(**kwargs):
            if kwargs.get("dry_run", True):
                return payload
            apply_calls.append(kwargs)
            return {"status": "success"}

        with (
            patch(
                "integrations.onec.catalog_sync.run_catalog_import",
                side_effect=side_effect,
            ),
            patch(
                "integrations.onec.importer.diagnose_reserved_over_quantity",
                side_effect=RuntimeError("diagnose failed"),
            ),
        ):
            result = run_scheduled_catalog_sync()
        self.assertEqual(result["reason"], "anomalies")
        self.assertFalse(result["applied"])
        self.assertEqual(apply_calls, [])
        row.refresh_from_db()
        self.assertEqual(row.status, OneCCatalogImportPlan.STATUS_READY)
