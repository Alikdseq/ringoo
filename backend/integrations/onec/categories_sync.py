"""
Ежедневная синхронизация категорий (папок) из 1С (Задача №4).

Получает полный список папок из 1С, проверяет техническую целостность выгрузки,
обновляет/создаёт категории, автоматически деактивирует отсутствующие категории
и их активные товары (с источником `onec_daily_categories`) и восстанавливает
ранее автоматически отключённые объекты при их возвращении в 1С.
Ручные деактивации (`manual`) не отменяются автоматически.
"""

from __future__ import annotations

import logging
import re
import time
from typing import Any

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.products.cache_utils import (
    SCOPE_CATEGORIES,
    SCOPE_HOME_COLLECTIONS,
    SCOPE_PRODUCTS,
    CatalogInvalidation,
    invalidate_catalog,
)
from apps.products.models import (
    Category,
    DEACTIVATION_SOURCE_NONE,
    DEACTIVATION_SOURCE_ONEC_DAILY_CATEGORIES,
    Product,
)
from apps.products.sync_models import OneCCatalogSyncLog
from integrations.onec.catalog_sync import (
    _new_run_id,
    _release_apply_lock,
    _release_scheduled_lock,
    _try_acquire_apply_lock,
    _try_acquire_scheduled_lock,
    reap_stale_running_applies,
)
from integrations.onec.client import OneCClient, OneCClientError
from integrations.onec.importer import _plan_categories, _unique_category_slug
from integrations.onec.parser import OneCFolder, parse_folders_xml

logger = logging.getLogger(__name__)

_MAX_CODE_LEN = 64
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")


def _is_valid_folder_code(code: Any) -> bool:
    if not isinstance(code, str):
        return False
    cleaned = code.strip()
    if not cleaned or len(cleaned) > _MAX_CODE_LEN:
        return False
    if _CONTROL_CHARS_RE.search(cleaned):
        return False
    return True


def validate_folders_snapshot(folders: Any) -> tuple[bool, list[str]]:
    """
    Обязательные проверки целостности выгрузки папок:
    1. Список не пустой.
    2. Структура элементов соответствует OneCFolder.
    3. Идентификаторы папок (code, parent_code) корректны, нет самоссылок.
    4. Нет дублирующихся onec_code.
    5. Нет циклов в цепочках parent_code внутри выгрузки.
    Папка без названия не блокирует выгрузку (см. _split_nameless_folders).
    """
    errors: list[str] = []
    if not isinstance(folders, list) or len(folders) == 0:
        return False, ["empty_folders: выгрузка папок пуста"]

    seen_codes: set[str] = set()
    duplicates: list[str] = []
    parent_by_code: dict[str, str] = {}
    for idx, folder in enumerate(folders):
        if not isinstance(folder, OneCFolder):
            errors.append(f"invalid_structure: элемент #{idx} не является OneCFolder")
            continue
        code = (folder.code or "").strip() if isinstance(folder.code, str) else ""
        if not _is_valid_folder_code(code):
            errors.append(f"invalid_code: некорректный идентификатор папки #{idx}: {folder.code!r}")
            continue
        if not isinstance(folder.name, str):
            errors.append(f"invalid_structure: некорректное название папки code={code!r}")
            continue
        parent_code = (folder.parent_code or "").strip() if folder.parent_code else ""
        if parent_code:
            if not _is_valid_folder_code(parent_code):
                errors.append(f"invalid_parent_code: некорректный parent_code={parent_code!r} у папки {code!r}")
                continue
            if parent_code == code:
                errors.append(f"self_parent: папка {code!r} ссылается сама на себя")
                continue
        if code in seen_codes:
            duplicates.append(code)
        else:
            seen_codes.add(code)
            parent_by_code[code] = parent_code

    if duplicates:
        sample = ", ".join(sorted(set(duplicates))[:10])
        errors.append(f"duplicate_onec_code: дублирующиеся коды папок ({sample})")

    cyclic = _find_parent_cycles(parent_by_code)
    if cyclic:
        sample = ", ".join(sorted(cyclic)[:10])
        errors.append(f"parent_cycle: циклическая иерархия папок ({sample})")

    return len(errors) == 0, errors


def _find_parent_cycles(parent_by_code: dict[str, str]) -> set[str]:
    cyclic: set[str] = set()
    for start in parent_by_code:
        path: list[str] = []
        on_path: set[str] = set()
        cur = start
        while cur in parent_by_code and cur not in cyclic:
            if cur in on_path:
                cyclic.update(path[path.index(cur):])
                break
            path.append(cur)
            on_path.add(cur)
            cur = parent_by_code[cur]
    return cyclic


def _split_nameless_folders(folders: list[OneCFolder]) -> tuple[list[OneCFolder], list[str]]:
    """
    Папка без названия: существующая категория остаётся как есть (не переименовывается
    в пустую строку и не отключается), новая не создаётся.
    """
    named: list[OneCFolder] = []
    nameless: list[str] = []
    for folder in folders:
        if (folder.name or "").strip():
            named.append(folder)
        else:
            nameless.append(folder.code.strip())
    return named, nameless


def _previous_successful_folders_count() -> int | None:
    prev = (
        OneCCatalogSyncLog.objects.filter(
            sync_type=OneCCatalogSyncLog.TYPE_CATEGORIES,
            status=OneCCatalogSyncLog.STATUS_SUCCESS,
        )
        .order_by("-finished_at", "-created_at")
        .first()
    )
    if prev is None:
        return None
    val = (prev.summary or {}).get("folders_received")
    if isinstance(val, int) and val > 0:
        return val
    return int(prev.records_received or 0) or None


def _build_anomaly_warnings(current_count: int, previous_count: int | None) -> list[dict[str, Any]]:
    """
    Сравнение с предыдущей успешной выгрузкой.
    Резкое уменьшение числа папок НЕ блокирует синхронизацию — только warning в SyncLog.
    """
    if not previous_count or previous_count <= 0:
        return []
    diff = previous_count - current_count
    if diff <= 0:
        return []
    drop_ratio = diff / previous_count
    if drop_ratio >= 0.5:
        return [
            {
                "type": "folders_count_sharp_drop",
                "previous_count": previous_count,
                "current_count": current_count,
                "drop_ratio": round(drop_ratio, 4),
                "message": (
                    f"Резкое уменьшение числа папок: было {previous_count}, "
                    f"стало {current_count} (-{round(drop_ratio * 100, 1)}%). "
                    "Синхронизация продолжена, т.к. выгрузка прошла проверки целостности."
                ),
            }
        ]
    return []


def run_daily_categories_sync(
    *,
    folders_xml: str | None = None,
    client: OneCClient | None = None,
    celery_task_id: str = "",
) -> dict[str, Any]:
    """
    Выполнить ежедневную синхронизацию категорий из 1С.
    Если `folders_xml` не передан — запрашивает через OneCClient.fetch_folders_xml().
    """
    t0 = time.monotonic()
    try:
        reap_stale_running_applies()
    except Exception:  # noqa: BLE001
        logger.warning("daily categories sync: stale SyncLog reaper failed", exc_info=True)
    run_id = _new_run_id()
    log = OneCCatalogSyncLog.objects.create(
        run_id=run_id,
        sync_type=OneCCatalogSyncLog.TYPE_CATEGORIES,
        source=OneCCatalogSyncLog.SOURCE_API if folders_xml is None else OneCCatalogSyncLog.SOURCE_FIXTURE,
        status=OneCCatalogSyncLog.STATUS_RUNNING,
        dry_run=False,
        started_at=timezone.now(),
        celery_task_id=celery_task_id or "",
    )

    # Порядок захвата как у почасовой задачи: scheduled lock → apply lock.
    # Оба захвата неблокирующие (cache.add), поэтому взаимная блокировка невозможна.
    if not _try_acquire_scheduled_lock(run_id):
        return _fail_log(
            log,
            t0,
            reason="scheduled_lock",
            errors=["scheduled_lock: выполняется автоматическая синхронизация каталога"],
        )
    apply_lock_held = False
    try:
        if not _try_acquire_apply_lock(run_id):
            return _fail_log(
                log,
                t0,
                reason="catalog_lock",
                errors=["catalog_lock: уже выполняется другая операция синхронизации каталога"],
            )
        apply_lock_held = True
        try:
            return _run_locked(log, t0, folders_xml=folders_xml, client=client)
        except Exception as exc:
            _record_apply_error(log, t0, exc)
            raise
    finally:
        if apply_lock_held:
            _release_apply_lock(run_id)
        _release_scheduled_lock(run_id)


def _record_apply_error(log: OneCCatalogSyncLog, t0: float, exc: BaseException) -> None:
    """Завершить RUNNING-запись как failed; уже финализированную не трогаем."""
    message = f"apply_error: {type(exc).__name__}: {exc}"[:500]
    try:
        OneCCatalogSyncLog.objects.filter(
            pk=log.pk,
            status=OneCCatalogSyncLog.STATUS_RUNNING,
        ).update(
            status=OneCCatalogSyncLog.STATUS_FAILED,
            finished_at=timezone.now(),
            duration_ms=int((time.monotonic() - t0) * 1000),
            errors_count=1,
            error_messages=[message],
            summary={"integrity_ok": False, "applied": False, "reason": "apply_error", "warnings": []},
        )
    except Exception:  # noqa: BLE001
        logger.exception("daily categories sync: failed to record apply_error for run %s", log.run_id)
    logger.error("daily categories sync failed (apply_error): %s", message)


def _protected_missing_ancestor_ids(folder_codes: set[str]) -> set[Any]:
    """
    Категории, отсутствующие в выгрузке, но являющиеся предками активной
    категории из выгрузки — их отключение оборвало бы навигацию к потомку.
    """
    by_id = {
        row[0]: row
        for row in Category.objects.values_list("id", "parent_id", "onec_code", "is_active")
    }
    protected: set[Any] = set()
    for _cat_id, parent_id, onec_code, is_active in by_id.values():
        if not is_active or (onec_code or "").strip() not in folder_codes:
            continue
        visited: set[Any] = set()
        cur = parent_id
        while cur and cur in by_id and cur not in visited:
            visited.add(cur)
            _, next_parent, code, _ = by_id[cur]
            code = (code or "").strip()
            if code and code not in folder_codes:
                protected.add(cur)
            cur = next_parent
    return protected


def _run_locked(
    log: OneCCatalogSyncLog,
    t0: float,
    *,
    folders_xml: str | None,
    client: OneCClient | None,
) -> dict[str, Any]:
    run_id = log.run_id

    # 1. Получение XML из 1С
    raw_xml = folders_xml
    if raw_xml is None:
        api = client or OneCClient()
        try:
            raw_xml = api.fetch_folders_xml()
        except (OneCClientError, Exception) as exc:  # noqa: BLE001
            return _fail_log(
                log,
                t0,
                reason="fetch_error",
                errors=[f"Ошибка подключения/получения папок из 1С: {exc}"],
            )

    if not raw_xml or not str(raw_xml).strip():
        return _fail_log(
            log,
            t0,
            reason="empty_response",
            errors=["Пустой ответ CatalogFolders/folders от 1С"],
        )

    # 2. Разбор XML
    try:
        folders = parse_folders_xml(raw_xml)
    except Exception as exc:  # noqa: BLE001
        return _fail_log(
            log,
            t0,
            reason="xml_parse_error",
            errors=[f"Ошибка разбора XML папок 1С: {exc}"],
        )

    # 3. Проверки целостности
    integrity_ok, integrity_errors = validate_folders_snapshot(folders)
    if not integrity_ok:
        return _fail_log(
            log,
            t0,
            reason="integrity_failed",
            errors=integrity_errors,
            folders_received=len(folders) if isinstance(folders, list) else 0,
        )

    # Все коды выгрузки (включая папки без названия) считаются присутствующими
    folder_codes = {(f.code or "").strip() for f in folders}
    named_folders, nameless_codes = _split_nameless_folders(folders)
    prev_count = _previous_successful_folders_count()
    warnings = _build_anomaly_warnings(len(folders), prev_count)
    if nameless_codes:
        warnings.append(
            {
                "type": "folder_missing_name",
                "codes": sorted(nameless_codes)[:50],
                "count": len(nameless_codes),
                "message": (
                    "Папки без названия пропущены: существующие категории сохранены "
                    "без изменений, новые не созданы."
                ),
            }
        )

    # 4. Планирование create/update через существующий _plan_categories
    cat_actions, cat_issues = _plan_categories(named_folders)

    # 5. Применение в одной транзакции (без физического удаления)
    now = timezone.now()
    categories_created = 0
    categories_updated = 0
    categories_skipped = 0
    categories_deactivated = 0
    categories_restored = 0
    products_deactivated = 0
    products_restored = 0
    kept_codes: list[str] = []

    with transaction.atomic():
        code_to_category: dict[str, Category] = {}
        for action in cat_actions:
            if action.action == "skip":
                categories_skipped += 1
                continue
            parent = None
            if action.parent_code:
                parent = (
                    code_to_category.get(action.parent_code)
                    or Category.objects.filter(onec_code=action.parent_code).first()
                )

            if action.action == "update" and action.site_id:
                cat = Category.objects.get(pk=action.site_id)
                current_code = (cat.onec_code or "").strip()
                incoming = (action.onec_code or "").strip()
                if current_code and current_code != incoming:
                    categories_skipped += 1
                    continue
                if action.parent_code and parent is None:
                    categories_skipped += 1
                    continue
                changed_fields: list[str] = []
                if cat.title != action.name:
                    cat.title = action.name
                    changed_fields.append("title")
                if not current_code and incoming:
                    cat.onec_code = incoming
                    changed_fields.append("onec_code")
                if cat.parent_id != (parent.pk if parent else None):
                    cat.parent = parent
                    changed_fields.append("parent")
                if changed_fields:
                    changed_fields.append("updated_at")
                    cat.save(update_fields=changed_fields)
                    categories_updated += 1
                code_to_category[incoming] = cat
            elif action.action == "create":
                if action.parent_code and parent is None:
                    categories_skipped += 1
                    continue
                already = Category.objects.filter(onec_code=action.onec_code).first()
                if already is not None:
                    cat = already
                    changed_fields = []
                    if cat.title != action.name:
                        cat.title = action.name
                        changed_fields.append("title")
                    if cat.parent_id != (parent.pk if parent else None):
                        cat.parent = parent
                        changed_fields.append("parent")
                    if changed_fields:
                        changed_fields.append("updated_at")
                        cat.save(update_fields=changed_fields)
                        categories_updated += 1
                else:
                    slug = _unique_category_slug(action.site_slug or action.name)
                    cat = Category.objects.create(
                        title=action.name,
                        slug=slug,
                        onec_code=action.onec_code,
                        parent=parent,
                        is_active=True,
                    )
                    categories_created += 1
                code_to_category[action.onec_code] = cat

        restored_fields = {
            "is_active": True,
            "deactivation_source": DEACTIVATION_SOURCE_NONE,
            "deactivated_at": None,
            "updated_at": now,
        }

        # 5a. Восстановление категорий, ранее отключённых именно этой задачей
        categories_restored = Category.objects.filter(
            onec_code__in=folder_codes,
            is_active=False,
            deactivation_source=DEACTIVATION_SOURCE_ONEC_DAILY_CATEGORIES,
        ).update(**restored_fields)

        # Предки активных категорий из выгрузки, отсутствующие в ней самой:
        # не отключаем, а ранее автоматически отключённых — восстанавливаем.
        kept_ids = _protected_missing_ancestor_ids(folder_codes)
        if kept_ids:
            categories_restored += Category.objects.filter(
                id__in=kept_ids,
                is_active=False,
                deactivation_source=DEACTIVATION_SOURCE_ONEC_DAILY_CATEGORIES,
            ).update(**restored_fields)
            kept_codes = sorted(
                Category.objects.filter(id__in=kept_ids, is_active=True).values_list("onec_code", flat=True)
            )
            if kept_codes:
                warnings.append(
                    {
                        "type": "parent_missing_kept_active",
                        "codes": kept_codes[:50],
                        "count": len(kept_codes),
                        "message": (
                            "Родительские категории отсутствуют в выгрузке 1С, но оставлены "
                            "активными, т.к. содержат активные дочерние категории из выгрузки."
                        ),
                    }
                )

        # Восстановление товаров, автоматически отключённых в активных сохраняемых категориях
        active_kept_cat_ids = list(
            Category.objects.filter(is_active=True)
            .filter(Q(onec_code__in=folder_codes) | Q(id__in=kept_ids))
            .values_list("id", flat=True)
        )
        if active_kept_cat_ids:
            products_restored = Product.objects.filter(
                category_id__in=active_kept_cat_ids,
                is_active=False,
                deactivation_source=DEACTIVATION_SOURCE_ONEC_DAILY_CATEGORIES,
            ).update(**restored_fields)

        # 5b. Деактивация категорий с onec_code, отсутствующих в полной выгрузке
        # (без onec_code, уже неактивные и сохраняемые предки — не трогаем)
        missing_cat_ids = list(
            Category.objects.exclude(onec_code__isnull=True)
            .exclude(onec_code="")
            .exclude(onec_code__in=folder_codes)
            .exclude(id__in=kept_ids)
            .filter(is_active=True)
            .values_list("id", flat=True)
        )
        if missing_cat_ids:
            deactivated_fields = {
                "is_active": False,
                "deactivation_source": DEACTIVATION_SOURCE_ONEC_DAILY_CATEGORIES,
                "deactivated_at": now,
                "updated_at": now,
            }
            categories_deactivated = Category.objects.filter(id__in=missing_cat_ids).update(
                **deactivated_fields
            )
            products_deactivated = Product.objects.filter(
                category_id__in=missing_cat_ids,
                is_active=True,
            ).update(**deactivated_fields)

        # 6. Инвалидация кэша только при наличии изменений. QuerySet.update не вызывает
        # сигналы, поэтому области указываются явно; выполнится один раз после commit
        # вместе с группой сигналов Category.save этой же транзакции.
        total_changes = (
            categories_created
            + categories_updated
            + categories_deactivated
            + categories_restored
            + products_deactivated
            + products_restored
        )
        cache_invalidation: CatalogInvalidation | None = None
        if total_changes > 0:
            cache_invalidation = invalidate_catalog(
                {SCOPE_PRODUCTS, SCOPE_CATEGORIES, SCOPE_HOME_COLLECTIONS},
                reason="onec_daily_categories_sync",
                run_id=run_id,
            )

    if cache_invalidation is not None and not cache_invalidation.ok:
        warnings.append(
            {
                "type": "cache_invalidation_failed",
                "failed_scopes": list(cache_invalidation.failed_scopes),
                "message": (
                    "Категории применены, но кэш каталога не инвалидирован — "
                    "сайт покажет изменения после истечения TTL кэша."
                ),
            }
        )

    duration_ms = int((time.monotonic() - t0) * 1000)
    summary = {
        "folders_received": len(folders),
        "previous_folders_count": prev_count,
        "categories_created": categories_created,
        "categories_updated": categories_updated,
        "categories_skipped": categories_skipped,
        "categories_deactivated": categories_deactivated,
        "categories_restored": categories_restored,
        "categories_kept_for_children": len(kept_codes),
        "folders_without_name": len(nameless_codes),
        "products_deactivated": products_deactivated,
        "products_restored": products_restored,
        "integrity_ok": True,
        "applied": True,
        "warnings": warnings,
        "plan_issues_count": len(cat_issues),
        "cache_invalidation": cache_invalidation.as_dict() if cache_invalidation else None,
    }
    log.status = OneCCatalogSyncLog.STATUS_SUCCESS
    log.finished_at = timezone.now()
    log.duration_ms = duration_ms
    log.records_received = len(folders)
    log.categories_created = categories_created
    log.categories_updated = categories_updated
    log.categories_skipped = categories_skipped
    log.errors_count = 0
    log.summary = summary
    log.save()

    return {
        "run_id": run_id,
        "status": log.status,
        "applied": True,
        "skipped": False,
        "duration_ms": duration_ms,
        **summary,
    }


def _fail_log(
    log: OneCCatalogSyncLog,
    t0: float,
    *,
    reason: str,
    errors: list[str],
    folders_received: int = 0,
) -> dict[str, Any]:
    duration_ms = int((time.monotonic() - t0) * 1000)
    log.status = OneCCatalogSyncLog.STATUS_FAILED
    log.finished_at = timezone.now()
    log.duration_ms = duration_ms
    log.records_received = folders_received
    log.errors_count = len(errors)
    log.error_messages = errors[:20]
    log.summary = {
        "folders_received": folders_received,
        "integrity_ok": False,
        "applied": False,
        "reason": reason,
        "warnings": [],
    }
    log.save()
    logger.warning("daily categories sync failed (%s): %s", reason, "; ".join(errors[:3]))
    return {
        "run_id": log.run_id,
        "status": log.status,
        "applied": False,
        "skipped": True,
        "reason": reason,
        "errors": errors,
        "duration_ms": duration_ms,
    }
