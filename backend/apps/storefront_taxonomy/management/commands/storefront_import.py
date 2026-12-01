"""
Импорт витринной структуры и правил классификации из CSV.

  python manage.py storefront_import --csv /path/to.csv
  python manage.py storefront_import --csv /path/to.csv --dry-run
"""

from __future__ import annotations

import json

from django.core.management.base import BaseCommand, CommandError

from apps.storefront_taxonomy.services.import_catalog import (
    ImportCatalogError,
    format_import_summary,
    run_storefront_import,
)


class Command(BaseCommand):
    help = (
        "Импорт витринных категорий и универсальных правил из CSV "
        "(UTF-8 BOM, разделитель `;`). Идемпотентно."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--csv",
            type=str,
            required=True,
            help="Путь к CSV исходных категорий 1С.",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Только отчёт без записи в БД.",
        )
        parser.add_argument(
            "--output",
            type=str,
            default=None,
            help="Путь для JSON-отчёта.",
        )

    def handle(self, *args, **options):
        csv_path = options["csv"]
        dry_run = bool(options.get("dry_run"))
        output = options.get("output")

        try:
            report = run_storefront_import(csv_path=csv_path, dry_run=dry_run)
        except ImportCatalogError as exc:
            raise CommandError(str(exc)) from exc
        except Exception as exc:
            raise CommandError(
                f"Ошибка импорта: {type(exc).__name__}: {exc}"
            ) from exc

        self.stdout.write(format_import_summary(report))
        payload = report.to_dict()
        if output:
            with open(output, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, ensure_ascii=False, indent=2)
            self.stdout.write(self.style.SUCCESS(f"Отчёт сохранён: {output}"))
        self.stdout.write(
            self.style.SUCCESS(
                "Import dry-run завершён." if dry_run else "Import применён."
            )
        )
