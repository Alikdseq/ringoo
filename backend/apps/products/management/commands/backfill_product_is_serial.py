"""
Повторно проставить Product.is_serial по текущим Stock.onec_series_id
и показать товары без подтверждённого seriesID (нет серийных остатков).

  python manage.py backfill_product_is_serial
  python manage.py backfill_product_is_serial --apply
"""

from __future__ import annotations

from django.core.management.base import BaseCommand
from django.db.models import Count, Q

from apps.products.cache_utils import SCOPE_PRODUCTS, invalidate_catalog
from apps.products.models import Product
from apps.stores.models import Stock


class Command(BaseCommand):
    help = "Backfill Product.is_serial from Stock.onec_series_id (sticky True only)."

    def add_arguments(self, parser):
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Persist is_serial=True for products with series stock rows.",
        )

    def handle(self, *args, **options):
        apply = bool(options["apply"])
        serial_ids = set(
            Stock.objects.exclude(onec_series_id="")
            .values_list("product_id", flat=True)
            .distinct()
        )
        to_latch = Product.objects.filter(pk__in=serial_ids, is_serial=False)
        latch_count = to_latch.count()
        already = Product.objects.filter(pk__in=serial_ids, is_serial=True).count()

        # Товары с onec_code без какого-либо seriesID в остатках — классификация
        # «несерийный» по правилу «нет seriesID», но без складских строк данных нет.
        no_series_evidence = (
            Product.objects.exclude(onec_code__isnull=True)
            .exclude(onec_code="")
            .exclude(pk__in=serial_ids)
            .annotate(
                stock_rows=Count("stock_items"),
                blank_series_rows=Count(
                    "stock_items",
                    filter=Q(stock_items__onec_series_id=""),
                ),
            )
            .order_by("title")
        )
        no_stock = no_series_evidence.filter(stock_rows=0)
        blank_only = no_series_evidence.filter(stock_rows__gt=0)

        self.stdout.write(
            f"serial stock products={len(serial_ids)} "
            f"already_is_serial={already} to_latch={latch_count}"
        )
        self.stdout.write(
            f"no seriesID evidence: no_stock_rows={no_stock.count()} "
            f"blank_series_only={blank_only.count()}"
        )
        sample = list(no_stock.values_list("onec_code", "title")[:20])
        if sample:
            self.stdout.write("sample onec_code without stock/seriesID:")
            for code, title in sample:
                self.stdout.write(f"  {code}\t{title}")

        if apply and latch_count:
            updated = to_latch.update(is_serial=True)
            self.stdout.write(self.style.SUCCESS(f"APPLY latched is_serial=True: {updated}"))
            if updated:
                invalidation = invalidate_catalog({SCOPE_PRODUCTS}, reason="backfill_product_is_serial")
                if not invalidation.ok:
                    self.stdout.write(self.style.ERROR(f"Кэш каталога не сброшен: {invalidation.error}"))
        elif apply:
            self.stdout.write("APPLY: nothing to latch")
        else:
            self.stdout.write("dry-run (pass --apply to persist)")
