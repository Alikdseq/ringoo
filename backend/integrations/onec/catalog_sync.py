"""
Безопасный запуск импорта каталога с журналом OneCCatalogSyncLog.

Не выполняет live HTTP, если ONE_C_API_ENABLED=false.
Параллельный apply блокируется cache.add (Redis в prod) + статусом SyncLog.
"""

from __future__ import annotations

import logging
import uuid
from datetime import timedelta
from typing import Any

from django.conf import settings
from django.core.cache import cache
from django.utils import timezone

logger = logging.getLogger(__name__)

# Глобальный ключ «последний успешный apply» храним как успешный SyncLog.
STALE_RUNNING_MINUTES = 120
APPLY_LOCK_CACHE_KEY = "onec:catalog:apply_lock"
SCHEDULED_SYNC_LOCK_KEY = "onec:catalog:scheduled_sync_lock"
SCHEDULED_SYNC_LOCK_SECONDS = 45 * 60


def _new_run_id() -> str:
    return f"onec-{timezone.now().strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:8]}"


def last_successful_apply():
    from apps.products.sync_models import OneCCatalogSyncLog

    return (
        OneCCatalogSyncLog.objects.filter(
            sync_type=OneCCatalogSyncLog.TYPE_CATALOG,
            dry_run=False,
            status=OneCCatalogSyncLog.STATUS_SUCCESS,
        )
        .order_by("-finished_at")
        .first()
    )


def reap_stale_running_applies() -> int:
    """
    Пометить зависшие STATUS_RUNNING (старше STALE_RUNNING_MINUTES) как failed.
    Не трогает свежие running и не сбрасывает без порога возраста.
    Обрабатывает импорт каталога и ежедневную синхронизацию категорий.
    """
    from apps.products.sync_models import OneCCatalogSyncLog

    cutoff = timezone.now() - timedelta(minutes=STALE_RUNNING_MINUTES)
    stale = OneCCatalogSyncLog.objects.filter(
        sync_type__in=[OneCCatalogSyncLog.TYPE_CATALOG, OneCCatalogSyncLog.TYPE_CATEGORIES],
        status=OneCCatalogSyncLog.STATUS_RUNNING,
        started_at__lt=cutoff,
    )
    n = 0
    for log in stale.iterator():
        log.status = OneCCatalogSyncLog.STATUS_FAILED
        log.finished_at = timezone.now()
        if log.started_at:
            log.duration_ms = int((log.finished_at - log.started_at).total_seconds() * 1000)
        msgs = list(log.error_messages or [])
        msgs.append(
            {
                "type": "stale_running",
                "message": (
                    f"Запись stuck running >{STALE_RUNNING_MINUTES} мин — "
                    "помечена failed (возможна незавершённая apply; сверьте каталог)."
                )[:400],
            }
        )
        log.error_messages = msgs
        log.errors_count = max(int(log.errors_count or 0), 1)
        log.summary = {**(log.summary or {}), "reason": "stale_running"}
        log.save(
            update_fields=[
                "status",
                "finished_at",
                "duration_ms",
                "error_messages",
                "errors_count",
                "summary",
            ]
        )
        n += 1
        logger.warning("reaped stale onec SyncLog run_id=%s", log.run_id)
    return n


def has_running_apply() -> bool:
    reap_stale_running_applies()
    if cache.get(APPLY_LOCK_CACHE_KEY):
        return True
    cutoff = timezone.now() - timedelta(minutes=STALE_RUNNING_MINUTES)
    from apps.products.sync_models import OneCCatalogSyncLog

    return OneCCatalogSyncLog.objects.filter(
        sync_type=OneCCatalogSyncLog.TYPE_CATALOG,
        dry_run=False,
        status=OneCCatalogSyncLog.STATUS_RUNNING,
        started_at__gte=cutoff,
    ).exists()


def _cache_persists_locks() -> bool:
    """DummyCache.add всегда True и ничего не хранит — для тестов/misconfig."""
    try:
        probe = f"{APPLY_LOCK_CACHE_KEY}:probe:{uuid.uuid4().hex}"
        if not cache.add(probe, "1", timeout=5):
            return True  # ключ занят — backend реально хранит
        ok = cache.get(probe) == "1"
        cache.delete(probe)
        return ok
    except Exception:  # noqa: BLE001
        return False


def _running_apply_in_db(*, exclude_run_id: str = "") -> bool:
    from apps.products.sync_models import OneCCatalogSyncLog

    cutoff = timezone.now() - timedelta(minutes=STALE_RUNNING_MINUTES)
    qs = OneCCatalogSyncLog.objects.filter(
        sync_type=OneCCatalogSyncLog.TYPE_CATALOG,
        dry_run=False,
        status=OneCCatalogSyncLog.STATUS_RUNNING,
        started_at__gte=cutoff,
    )
    if exclude_run_id:
        qs = qs.exclude(run_id=exclude_run_id)
    return qs.exists()


def _try_acquire_apply_lock(run_id: str) -> bool:
    """
    Атомарный lock через cache.add (в prod — Redis).
    Если cache не персистит (DummyCache) — fallback на отсутствие SyncLog running.
    """
    ttl = max(60, STALE_RUNNING_MINUTES * 60)
    if _cache_persists_locks():
        return bool(cache.add(APPLY_LOCK_CACHE_KEY, run_id, timeout=ttl))
    logger.warning("onec apply lock: cache backend does not persist; using SyncLog running check only")
    return not _running_apply_in_db()


def _release_apply_lock(run_id: str) -> None:
    current = cache.get(APPLY_LOCK_CACHE_KEY)
    if current == run_id:
        cache.delete(APPLY_LOCK_CACHE_KEY)


def probe_connection(*, user=None) -> dict[str, Any]:
    """
    Лёгкая проверка: создаёт SyncLog TYPE_PROBE.
    Не пишет каталог. Live GET только при ONE_C_API_ENABLED.
    """
    from apps.products.sync_models import OneCCatalogSyncLog
    from integrations.onec.client import OneCClient, OneCClientError

    log = OneCCatalogSyncLog.objects.create(
        run_id=_new_run_id(),
        sync_type=OneCCatalogSyncLog.TYPE_PROBE,
        source=OneCCatalogSyncLog.SOURCE_API,
        status=OneCCatalogSyncLog.STATUS_RUNNING,
        dry_run=True,
        started_at=timezone.now(),
        triggered_by=user if getattr(user, "is_authenticated", False) else None,
    )
    started = timezone.now()
    try:
        if not getattr(settings, "ONE_C_API_ENABLED", False):
            raise OneCClientError("ONE_C_API_ENABLED=false — проверка сети пропущена")
        client = OneCClient()
        # HEAD/GET folders — минимальный smoke без записи
        xml = client.fetch_folders_xml()
        ok = bool(xml and len(xml) > 20)
        log.status = OneCCatalogSyncLog.STATUS_SUCCESS if ok else OneCCatalogSyncLog.STATUS_FAILED
        log.summary = {"folders_xml_bytes": len(xml or "")}
        if not ok:
            log.error_messages = ["Пустой ответ CatalogFolders/folders"]
            log.errors_count = 1
    except Exception as exc:  # noqa: BLE001
        log.status = OneCCatalogSyncLog.STATUS_FAILED
        log.errors_count = 1
        # Без секретов
        log.error_messages = [str(exc)[:500]]
        logger.warning("onec probe failed: %s", exc)
    finally:
        log.finished_at = timezone.now()
        log.duration_ms = int((log.finished_at - started).total_seconds() * 1000)
        log.save()
    return serialize_sync_log(log)


def run_catalog_import(
    *,
    dry_run: bool = True,
    from_api: bool = True,
    user=None,
    folders_path: str = "",
    products_path: str = "",
    celery_task_id: str = "",
    snapshot_policy: str | None = None,
    plan_id: str | None = None,
    full_snapshot_acknowledged: bool = False,
) -> dict[str, Any]:
    """
    Dry-run: строит план, сохраняет в PostgreSQL, возвращает plan_id.
    Apply: только по plan_id (не пересобирает XML/API). D.2.1/D.2.3.
    full_snapshot APPLY требует full_snapshot_acknowledged=True.
    """
    from apps.products.sync_models import OneCCatalogSyncLog
    from integrations.onec.importer import (
        ImportMode,
        fetch_and_plan_from_api,
        normalize_snapshot_policy,
        plan_catalog_import,
    )
    from integrations.onec.plan_store import (
        PlanStoreError,
        apply_saved_plan,
        persist_plan_after_dry_run,
    )
    policy = normalize_snapshot_policy(snapshot_policy)

    if not dry_run:
        if not plan_id:
            raise RuntimeError(
                "APPLY требует plan_id сохранённого DRY-RUN плана "
                "(нельзя пересобрать план из XML/API)."
            )
        if from_api and not getattr(settings, "ONE_C_API_ENABLED", False):
            raise RuntimeError("ONE_C_API_ENABLED=false — apply из API запрещён")

    run_id = _new_run_id()
    apply_lock_held = False
    if not dry_run:
        if not _try_acquire_apply_lock(run_id):
            raise RuntimeError("Уже выполняется apply каталога — дождитесь завершения")
        apply_lock_held = True
        if _running_apply_in_db(exclude_run_id=run_id):
            _release_apply_lock(run_id)
            apply_lock_held = False
            raise RuntimeError("Уже выполняется apply каталога — дождитесь завершения")

    source = OneCCatalogSyncLog.SOURCE_API if from_api else OneCCatalogSyncLog.SOURCE_FILE
    if not dry_run:
        source = OneCCatalogSyncLog.SOURCE_FILE  # apply by plan_id; XML/API not re-fetched
    log = OneCCatalogSyncLog.objects.create(
        run_id=run_id,
        sync_type=OneCCatalogSyncLog.TYPE_CATALOG,
        source=source,
        status=OneCCatalogSyncLog.STATUS_RUNNING,
        dry_run=dry_run,
        started_at=timezone.now(),
        triggered_by=user if getattr(user, "is_authenticated", False) else None,
        celery_task_id=celery_task_id or "",
    )
    started = timezone.now()
    try:
        from integrations.onec.reporting import (
            build_issue_counts,
            issue_for_log,
            partition_issues,
        )

        apply_result: dict[str, Any] | None = None
        saved_plan_meta: dict[str, Any] = {}

        if dry_run:
            mode = ImportMode.DRY_RUN
            if from_api:
                plan = fetch_and_plan_from_api(mode=mode, snapshot_policy=policy)
            else:
                from pathlib import Path

                plan = plan_catalog_import(
                    Path(folders_path),
                    Path(products_path),
                    mode=mode,
                    snapshot_policy=policy,
                )
            plan.run_id = run_id

            s = plan.summary or {}
            partitioned = partition_issues(plan.issues or [])
            issue_counts = build_issue_counts(partitioned)

            log.records_received = int(plan.product_row_count or 0) + int(plan.folder_count or 0)
            log.categories_created = int(s.get("categories_create") or 0)
            log.categories_updated = int(s.get("categories_update") or 0)
            log.categories_skipped = int(s.get("categories_skip") or 0)
            log.products_created = int(s.get("products_create") or 0)
            log.products_updated = int(s.get("products_update") or 0)
            log.products_skipped = int(s.get("products_skip") or 0)
            log.stocks_upserted = int(s.get("stocks_upsert") or 0)
            log.stocks_skipped = int(s.get("stocks_skip") or 0)
            log.errors_count = int(issue_counts["errors_count"])
            log_msgs: list[Any] = []
            for i in (partitioned["blocker"] + partitioned["error"])[:80]:
                log_msgs.append(issue_for_log(i))
            for i in partitioned["warning"][:40]:
                log_msgs.append(issue_for_log(i))
            for i in partitioned["info"][:5]:
                log_msgs.append(issue_for_log(i))
            log.error_messages = log_msgs

            try:
                saved = persist_plan_after_dry_run(
                    plan, user=user, dry_run_sync_log=log
                )
                saved_plan_meta = {
                    "plan_id": str(saved.plan_id),
                    "plan_checksum": saved.checksum,
                    "plan_expires_at": saved.expires_at.isoformat(),
                    "plan_schema_version": saved.schema_version,
                    "snapshot_policy": saved.snapshot_policy,
                }
            except PlanStoreError as exc:
                raise RuntimeError(f"Не удалось сохранить план: {exc}") from exc

            log.summary = {
                "folder_count": plan.folder_count,
                "product_row_count": plan.product_row_count,
                "unique_product_count": plan.unique_product_count,
                "mode": plan.mode,
                "plan_run_id": plan.run_id,
                "counters_source": "planned",
                "planned_stocks_upsert": int(s.get("stocks_upsert") or 0),
                "planned_stocks_to_zero": int(s.get("stocks_to_zero") or 0),
                "stock_series_rows": int(s.get("stock_series_rows") or 0),
                "warnings_count": issue_counts["warnings_count"],
                "info_count": issue_counts["info_count"],
                "blockers_count": issue_counts["blockers_count"],
                "anomalies_count": 0,
                "stocks_zeroed": 0,
                "stocks_skipped_idempotent": 0,
                **{k: s.get(k) for k in s},
                **issue_counts,
                **saved_plan_meta,
            }
        else:
            # APPLY by plan_id only — no XML/API rebuild.
            apply_result = apply_saved_plan(
                plan_id,
                full_snapshot_acknowledged=bool(full_snapshot_acknowledged),
            )
            saved_plan_meta = {
                "plan_id": str(plan_id),
                "counters_source": "applied",
                "apply_run_id": apply_result.get("run_id") or run_id,
                "full_snapshot_acknowledged": bool(full_snapshot_acknowledged),
            }
            log.products_created = int(apply_result.get("products_created") or 0)
            log.products_updated = int(apply_result.get("products_updated") or 0)
            log.stocks_upserted = int(apply_result.get("stocks_upserted") or 0)
            stock_zeroed = int(apply_result.get("stocks_zeroed") or 0)
            stock_idem = int(apply_result.get("stocks_skipped_idempotent") or 0)
            log.stocks_skipped = stock_idem
            anomalies = int(apply_result.get("reserved_over_quantity_count") or 0)
            log.categories_created = int(apply_result.get("categories") or 0)
            log.summary = {
                "counters_source": "applied",
                "stocks_zeroed": stock_zeroed,
                "stocks_skipped_idempotent": stock_idem,
                "stocks_upserted_applied": log.stocks_upserted,
                "anomalies_count": anomalies,
                "reserved_over_quantity_count": anomalies,
                **saved_plan_meta,
            }
            _record_cache_invalidation(log, apply_result.get("cache_invalidation"))

        if log.errors_count > 0:
            log.status = OneCCatalogSyncLog.STATUS_PARTIAL
        else:
            log.status = OneCCatalogSyncLog.STATUS_SUCCESS
    except Exception as exc:  # noqa: BLE001
        logger.exception("onec catalog sync failed run=%s", log.run_id)
        log.status = OneCCatalogSyncLog.STATUS_FAILED
        log.errors_count = max(int(log.errors_count or 0), 1)
        stop_reason = str(exc)[:500]
        log.error_messages = list(log.error_messages or []) + [
            {"type": "stop", "class": "blocker", "message": stop_reason}
        ]
        summary = dict(log.summary or {})
        summary["stop_reason"] = stop_reason
        log.summary = summary
    finally:
        log.finished_at = timezone.now()
        log.duration_ms = int((log.finished_at - started).total_seconds() * 1000)
        log.save()
        if apply_lock_held:
            _release_apply_lock(run_id)

    payload = serialize_sync_log(log)
    summary = log.summary or {}
    if summary.get("plan_id"):
        payload["plan_id"] = summary.get("plan_id")
        payload["plan_checksum"] = summary.get("plan_checksum")
        payload["plan_expires_at"] = summary.get("plan_expires_at")
    return payload


def _record_cache_invalidation(log, invalidation: dict[str, Any] | None) -> None:
    """
    applied_at — момент commit APPLY; cache_invalidated_at — момент успешной инвалидации.
    Сбой инвалидации не откатывает закоммиченный APPLY, но явно фиксируется в SyncLog.
    """
    summary = dict(log.summary or {})
    summary["applied_at"] = (invalidation or {}).get("committed_at") or timezone.now().isoformat()
    summary["cache_invalidation"] = invalidation
    summary["cache_invalidated_at"] = (invalidation or {}).get("invalidated_at")
    log.summary = summary
    if invalidation and invalidation.get("status") == "failed":
        message = (
            "Каталог применён, но кэш каталога не инвалидирован "
            f"(status={invalidation.get('status')}, scopes={invalidation.get('failed_scopes') or invalidation.get('scopes')}): "
            f"{invalidation.get('error') or ''}"
        )[:500]
        log.error_messages = list(log.error_messages or []) + [
            {"type": "cache_invalidation_failed", "class": "warning", "message": message}
        ]
        logger.error("onec catalog apply run=%s: %s", log.run_id, message)


def serialize_sync_log(log) -> dict[str, Any]:
    summary = log.summary or {}
    return {
        "id": str(log.pk),
        "run_id": log.run_id,
        "sync_type": log.sync_type,
        "source": log.source,
        "status": log.status,
        "dry_run": log.dry_run,
        "started_at": log.started_at.isoformat() if log.started_at else None,
        "finished_at": log.finished_at.isoformat() if log.finished_at else None,
        "duration_ms": log.duration_ms,
        "records_received": log.records_received,
        "categories_created": log.categories_created,
        "categories_updated": log.categories_updated,
        "categories_skipped": log.categories_skipped,
        "products_created": log.products_created,
        "products_updated": log.products_updated,
        "products_skipped": log.products_skipped,
        "stocks_upserted": log.stocks_upserted,
        "stocks_skipped": log.stocks_skipped,
        "stocks_zeroed": int(summary.get("stocks_zeroed") or 0),
        "stocks_skipped_idempotent": int(summary.get("stocks_skipped_idempotent") or 0),
        "warnings_count": int(summary.get("warnings_count") or 0),
        "info_count": int(summary.get("info_count") or 0),
        "anomalies_count": int(summary.get("anomalies_count") or 0),
        "errors_count": log.errors_count,
        "stop_reason": summary.get("stop_reason") or None,
        "error_messages": log.error_messages,
        "summary": log.summary,
        "celery_task_id": log.celery_task_id,
        "triggered_by_id": str(log.triggered_by_id) if log.triggered_by_id else None,
        "created_at": log.created_at.isoformat() if log.created_at else None,
    }


def _is_exact_zero(mapping: dict[str, Any], key: str) -> bool:
    if key not in mapping:
        return False
    raw = mapping[key]
    if isinstance(raw, bool) or raw is None:
        return False
    try:
        return int(raw) == 0
    except (TypeError, ValueError):
        return False


def _try_acquire_scheduled_lock(token: str) -> bool:
    """Один автоматический прогон за раз. Без устойчивого cache.add запуск запрещён."""
    if not _cache_persists_locks():
        logger.warning("scheduled catalog sync lock unavailable: cache does not persist")
        return False
    try:
        return bool(cache.add(SCHEDULED_SYNC_LOCK_KEY, token, timeout=SCHEDULED_SYNC_LOCK_SECONDS))
    except Exception as exc:  # noqa: BLE001
        logger.warning("scheduled catalog sync lock unavailable: %s", exc)
        return False


def _release_scheduled_lock(token: str) -> None:
    if cache.get(SCHEDULED_SYNC_LOCK_KEY) == token:
        cache.delete(SCHEDULED_SYNC_LOCK_KEY)


def auto_apply_block_reason(
    dry_run: dict[str, Any],
    *,
    anomaly_count: int,
    allow_full_snapshot: bool = False,
) -> str | None:
    """
    None — план можно передать в apply_saved_plan.
    Иначе код причины, почему автоматический APPLY запрещён.
    Сомнение трактуется как запрет.

    allow_full_snapshot=True — почасовой полный снимок:
    stocks_to_zero разрешены, предупреждения не блокируют,
    обязательна проверка полноты (все confirmed склады в выгрузке).
    """
    from apps.products.sync_models import OneCCatalogImportPlan
    from integrations.onec.importer import (
        SnapshotPolicy,
        full_snapshot_completeness_block_reason,
    )
    from integrations.onec.plan_security import catalog_plan_checksum
    from integrations.onec.plan_store import PlanStoreError, deserialize_catalog_plan
    from integrations.onec.reporting import partition_issues

    status = (dry_run.get("status") or "").strip()
    if status == "failed":
        return "dry_run_failed"
    if status != "success":
        return "dry_run_not_success"

    summary = dry_run.get("summary") if isinstance(dry_run.get("summary"), dict) else {}
    plan_id = dry_run.get("plan_id") or summary.get("plan_id")
    if not plan_id:
        return "plan_missing"

    try:
        row = OneCCatalogImportPlan.objects.get(pk=plan_id)
    except (OneCCatalogImportPlan.DoesNotExist, ValueError, TypeError):
        return "plan_missing"

    if row.status != OneCCatalogImportPlan.STATUS_READY:
        return "plan_not_ready"
    if row.expires_at <= timezone.now():
        return "plan_expired"

    expected_policy = (
        SnapshotPolicy.FULL_SNAPSHOT.value
        if allow_full_snapshot
        else SnapshotPolicy.PRESENT_ONLY.value
    )
    policy = (row.snapshot_policy or "").strip()
    summary_policy = summary.get("snapshot_policy")
    if policy != expected_policy or summary_policy != expected_policy:
        return "snapshot_policy"

    if not _is_exact_zero(summary, "errors_count") or not _is_exact_zero(dry_run, "errors_count"):
        return "errors"
    if not _is_exact_zero(summary, "blockers_count") or not _is_exact_zero(summary, "apply_blockers"):
        return "blockers"
    if (
        not _is_exact_zero(summary, "anomalies_count")
        or not _is_exact_zero(dry_run, "anomalies_count")
        or anomaly_count != 0
    ):
        return "anomalies"
    if summary.get("apply_allowed") is not True:
        return "apply_not_allowed"

    if not allow_full_snapshot:
        if not _is_exact_zero(summary, "warnings_count") or not _is_exact_zero(
            dry_run, "warnings_count"
        ):
            return "warnings"
        if not _is_exact_zero(summary, "planned_stocks_to_zero") or not _is_exact_zero(
            summary, "stocks_to_zero"
        ):
            return "stocks_to_zero"

    try:
        restored = deserialize_catalog_plan(
            row.canonical_payload, storage_version=row.storage_version
        )
    except PlanStoreError:
        return "checksum_mismatch"
    if catalog_plan_checksum(restored) != row.checksum:
        return "checksum_mismatch"
    if summary.get("plan_checksum") != row.checksum:
        return "checksum_mismatch"
    if dry_run.get("plan_checksum") not in (None, row.checksum):
        return "checksum_mismatch"
    if restored.snapshot_policy != expected_policy:
        return "snapshot_policy"
    if restored.apply_blockers:
        return "blockers"

    partitioned = partition_issues(restored.issues or [])
    if partitioned["blocker"] or partitioned["error"]:
        return "errors"
    if not allow_full_snapshot:
        if restored.stocks_to_zero:
            return "stocks_to_zero"
        if partitioned["warning"]:
            return "warnings"
        return None

    completeness = full_snapshot_completeness_block_reason(restored)
    if completeness:
        return completeness
    if summary.get("full_snapshot_complete") is not True:
        return summary.get("full_snapshot_block_reason") or "incomplete_warehouses"
    return None


def run_scheduled_catalog_sync() -> dict[str, Any]:
    """
    Beat: свежий DRY-RUN FULL_SNAPSHOT из 1С, затем APPLY только после
    проверки полноты (все confirmed склады, нет blockers/errors).
    full_snapshot_acknowledged ставится автоматически только после этих проверок.
    """
    from integrations.onec.importer import SnapshotPolicy, diagnose_reserved_over_quantity

    token = _new_run_id()
    if not _try_acquire_scheduled_lock(token):
        logger.warning("scheduled catalog sync skipped: scheduled_lock")
        return {"skipped": True, "applied": False, "reason": "scheduled_lock"}

    try:
        dry_run = run_catalog_import(
            dry_run=True,
            from_api=True,
            snapshot_policy=SnapshotPolicy.FULL_SNAPSHOT.value,
        )
        try:
            raw_anomalies = diagnose_reserved_over_quantity().get("anomaly_count")
            anomaly_count = raw_anomalies if type(raw_anomalies) is int and raw_anomalies >= 0 else -1
        except Exception:  # noqa: BLE001
            logger.warning("scheduled catalog sync skipped: anomalies")
            return {
                "skipped": True,
                "applied": False,
                "reason": "anomalies",
                "plan_id": dry_run.get("plan_id"),
                "dry_run_status": dry_run.get("status"),
            }
        reason = auto_apply_block_reason(
            dry_run,
            anomaly_count=anomaly_count,
            allow_full_snapshot=True,
        )
        plan_id = dry_run.get("plan_id") or (dry_run.get("summary") or {}).get("plan_id")
        if reason:
            logger.warning("scheduled catalog sync skipped: %s", reason)
            return {
                "skipped": True,
                "applied": False,
                "reason": reason,
                "plan_id": plan_id,
                "dry_run_status": dry_run.get("status"),
                "snapshot_policy": SnapshotPolicy.FULL_SNAPSHOT.value,
            }

        try:
            applied = run_catalog_import(
                dry_run=False,
                from_api=False,
                plan_id=str(plan_id),
                snapshot_policy=SnapshotPolicy.FULL_SNAPSHOT.value,
                full_snapshot_acknowledged=True,
            )
        except Exception:  # noqa: BLE001
            logger.exception("scheduled catalog sync apply result is uncertain plan_id=%s", plan_id)
            return {
                "skipped": True,
                "applied": False,
                "reason": "apply_uncertain",
                "plan_id": str(plan_id),
                "dry_run_status": dry_run.get("status"),
                "snapshot_policy": SnapshotPolicy.FULL_SNAPSHOT.value,
            }
        ok = applied.get("status") == "success"
        if not ok:
            logger.warning(
                "scheduled catalog sync apply finished status=%s",
                applied.get("status"),
            )
        return {
            "skipped": not ok,
            "applied": ok,
            "reason": None if ok else "apply_failed",
            "plan_id": str(plan_id),
            "dry_run_status": dry_run.get("status"),
            "apply_status": applied.get("status"),
            "snapshot_policy": SnapshotPolicy.FULL_SNAPSHOT.value,
            "stocks_zeroed": (applied.get("summary") or {}).get("stocks_zeroed"),
            "cache_invalidation_status": ((applied.get("summary") or {}).get("cache_invalidation") or {}).get(
                "status"
            ),
        }
    finally:
        _release_scheduled_lock(token)


def sync_status_payload() -> dict[str, Any]:
    from apps.products.sync_models import OneCCatalogSyncLog

    last_ok = last_successful_apply()
    last_any = (
        OneCCatalogSyncLog.objects.filter(sync_type=OneCCatalogSyncLog.TYPE_CATALOG).order_by("-created_at").first()
    )
    age_hours = None
    stale = True
    if last_ok and last_ok.finished_at:
        age_hours = round((timezone.now() - last_ok.finished_at).total_seconds() / 3600.0, 2)
        threshold = int(getattr(settings, "ONE_C_CATALOG_STALE_HOURS", 24) or 24)
        stale = age_hours > threshold

    return {
        "api_enabled": bool(getattr(settings, "ONE_C_API_ENABLED", False)),
        "catalog_sync_enabled": bool(getattr(settings, "ONE_C_CATALOG_SYNC_ENABLED", False)),
        "partner_sync_on_register": bool(getattr(settings, "ONE_C_SYNC_PARTNER_ON_REGISTER", False)),
        "apply_running": has_running_apply(),
        "last_success": serialize_sync_log(last_ok) if last_ok else None,
        "last_run": serialize_sync_log(last_any) if last_any else None,
        "data_age_hours": age_hours,
        "data_stale": stale if last_ok else True,
        "stale_threshold_hours": int(getattr(settings, "ONE_C_CATALOG_STALE_HOURS", 24) or 24),
    }
