"""
Применение витринной классификации к назначениям товаров.

  python manage.py storefront_apply --dry-run
  python manage.py storefront_apply --confirm
  python manage.py storefront_apply --confirm --limit 100
"""

from __future__ import annotations

import json

from django.core.management.base import BaseCommand, CommandError

from apps.storefront_taxonomy.services.apply_classification import (
    ApplyClassificationError,
    format_apply_summary,
    run_storefront_apply,
)


class Command(BaseCommand):
    help = (
        "Apply классификации storefront taxonomy: Assignment / Event / Run / Queue. "
        "Не изменяет Product.category. Для записи нужен --confirm."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Классифицировать и посчитать статистику без записи.",
        )
        parser.add_argument(
            "--confirm",
            action="store_true",
            help="Явное подтверждение массовой записи в БД.",
        )
        parser.add_argument(
            "--limit",
            type=int,
            default=None,
            help="Ограничить число товаров (диагностика).",
        )
        parser.add_argument(
            "--output",
            type=str,
            default=None,
            help="Путь для JSON-отчёта.",
        )

    def handle(self, *args, **options):
        dry_run = bool(options.get("dry_run"))
        confirm = bool(options.get("confirm"))
        limit = options.get("limit")
        output = options.get("output")

        if not dry_run and not confirm:
            raise CommandError(
                "Для записи укажите --confirm. Для проверки без записи — --dry-run."
            )
        if dry_run and confirm:
            self.stdout.write(
                self.style.WARNING(
                    "--dry-run имеет приоритет: запись не выполняется."
                )
            )
            confirm = False

        try:
            report = run_storefront_apply(
                dry_run=dry_run,
                confirm=confirm,
                limit=limit,
            )
        except ApplyClassificationError as exc:
            raise CommandError(str(exc)) from exc
        except Exception as exc:
            raise CommandError(
                f"Ошибка Apply: {type(exc).__name__}: {exc}"
            ) from exc

        self.stdout.write(format_apply_summary(report))
        payload = report.to_dict()
        if output:
            with open(output, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, ensure_ascii=False, indent=2)
            self.stdout.write(self.style.SUCCESS(f"Отчёт сохранён: {output}"))
        self.stdout.write(
            self.style.SUCCESS(
                "Apply dry-run завершён." if dry_run else "Apply применён."
            )
        )
