"""Celery: синхронизация каталога 1С."""

from __future__ import annotations

import logging


from config.optional_task import shared_task

logger = logging.getLogger(__name__)


@shared_task(bind=True, max_retries=1, default_retry_delay=120)
def run_onec_catalog_sync_task(
    self,
    *,
    dry_run: bool = True,
    user_id: str | None = None,
    plan_id: str | None = None,
    full_snapshot_acknowledged: bool = False,
):
    """
    Асинхронный dry-run/apply каталога.
    APPLY только с plan_id (D.2.1). full_snapshot требует ack (D.2.3).
    """
    from django.contrib.auth import get_user_model

    from integrations.onec.catalog_sync import run_catalog_import

    user = None
    if user_id:
        User = get_user_model()
        user = User.objects.filter(pk=user_id).first()

    if not dry_run and not plan_id:
        raise RuntimeError("Celery APPLY требует plan_id")

    return run_catalog_import(
        dry_run=dry_run,
        from_api=True if dry_run else False,
        user=user,
        celery_task_id=getattr(self.request, "id", "") or "",
        plan_id=plan_id if not dry_run else None,
        full_snapshot_acknowledged=bool(full_snapshot_acknowledged),
    )


@shared_task
def scheduled_onec_catalog_sync_task():
    """
    Beat: DRY-RUN каталога из 1С и APPLY только безопасного PRESENT_ONLY плана.
    """
    from integrations.onec.catalog_sync import run_scheduled_catalog_sync

    return run_scheduled_catalog_sync()


@shared_task(bind=True)
def scheduled_onec_categories_sync_task(self):
    """
    Beat (03:00 Europe/Moscow): ежедневная синхронизация категорий (папок) из 1С.
    Отдельная от почасовой синхронизации остатков задача.
    """
    from integrations.onec.categories_sync import run_daily_categories_sync

    return run_daily_categories_sync(celery_task_id=getattr(self.request, "id", "") or "")


@shared_task
def refresh_home_collections_task():
    """Пересчёт и прогрев кэша подборок главной (блок 11)."""
    from apps.products.catalog_analytics import (
        get_popular_now_products,
        get_todays_products,
        invalidate_home_collection_cache,
    )

    invalidate_home_collection_cache()
    popular, popular_mode = get_popular_now_products(use_cache=False)
    todays, todays_mode = get_todays_products(use_cache=False)
    return {
        "popular_count": len(popular),
        "popular_mode": popular_mode,
        "todays_count": len(todays),
        "todays_mode": todays_mode,
    }
