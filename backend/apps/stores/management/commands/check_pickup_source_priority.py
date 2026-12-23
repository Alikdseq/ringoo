"""
Read-only сверка pickup_source_priority.json с магазинами в БД.

  python manage.py check_pickup_source_priority

Ничего не изменяет. Код выхода ≠ 0, если найдены проблемы.
"""

from django.core.management.base import BaseCommand, CommandError

from apps.stores.models import Store
from apps.stores.pickup_priority import (
    PickupPriorityConfigError,
    configured_path,
    load_pickup_priority,
)
from integrations.onec.orders import INTERNAL_WAREHOUSE_SLUG
from integrations.onec.warehouse_map import CONFIRMED_WAREHOUSES


class Command(BaseCommand):
    help = "Проверить очередь источников самовывоза против магазинов в БД (без изменений)."

    def handle(self, *args, **options):
        path = configured_path()
        try:
            config = load_pickup_priority(path)
        except PickupPriorityConfigError as exc:
            raise CommandError(f"{path}: {exc}") from exc

        confirmed = {w.suggested_slug: w for w in CONFIRMED_WAREHOUSES}
        stores = {s.slug: s for s in Store.objects.filter(slug__in=config.all_slugs)}
        problems: list[str] = []

        for slug in sorted(config.all_slugs):
            store = stores.get(slug)
            if store is None:
                problems.append(f"{slug}: магазин не найден в БД")
                continue
            if not store.is_active:
                problems.append(f"{slug}: магазин неактивен")
            expected = confirmed.get(slug)
            if expected is None:
                problems.append(f"{slug}: нет подтверждённого склада 1С")
            else:
                if (store.onec_warehouse_id or "").strip() != expected.warehouse_id:
                    problems.append(
                        f"{slug}: onec_warehouse_id={store.onec_warehouse_id!r}, ожидается {expected.warehouse_id}"
                    )
                if store.is_warehouse != expected.is_warehouse:
                    problems.append(f"{slug}: is_warehouse={store.is_warehouse}, ожидается {expected.is_warehouse}")

        if INTERNAL_WAREHOUSE_SLUG not in config.all_slugs:
            problems.append(f"{INTERNAL_WAREHOUSE_SLUG}: внутренний склад не участвует в очередях")

        unconfigured = Store.objects.filter(is_active=True, is_warehouse=False).exclude(slug__in=list(config.priority))
        for store in unconfigured.order_by("slug"):
            problems.append(f"{store.slug}: активная точка выдачи без очереди (только локальный остаток)")

        warehouse = stores.get(INTERNAL_WAREHOUSE_SLUG)
        if warehouse is not None:
            self.stdout.write(f"{INTERNAL_WAREHOUSE_SLUG}: адрес в БД — {warehouse.address!r}")
        self.stdout.write(
            f"{path}: version={config.version}, distance_method={config.distance_method}, "
            f"точек выдачи={len(config.priority)}"
        )

        if problems:
            for problem in problems:
                self.stderr.write(problem)
            raise CommandError(f"Найдено проблем: {len(problems)}")
        self.stdout.write(self.style.SUCCESS("OK: конфигурация соответствует БД"))
