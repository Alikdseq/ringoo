"""
Массовая привязка фотографий к Product по точному Product.onec_code.

По умолчанию — DRY RUN (без записи в БД).

  python manage.py import_product_photos_by_code --source "C:/ringoo/frontend/public/Ринго"
  python manage.py import_product_photos_by_code --source "..." --report reports/photos_dry.json

APPLY только после проверки отчёта:

  python manage.py import_product_photos_by_code --source "..." --apply --i-understand-apply

Опции:
  --append-gallery     добавить кадры к товарам, у которых уже есть фото (main не меняем)
  --replace-existing   удалить текущие ProductImage и загрузить заново (опасно; только явно)
"""

from __future__ import annotations

from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from apps.products.services.product_photo_by_code import (
    apply_plan,
    build_plan,
    summarize_report,
    write_report_json,
)


def _default_source() -> Path:
    # backend/ → repo root → frontend/public/Ринго
    repo = Path(settings.BASE_DIR).resolve().parent
    return repo / "frontend" / "public" / "Ринго"


class Command(BaseCommand):
    help = (
        "Сопоставить файлы фото с Product.onec_code и (опционально) загрузить в ProductImage. "
        "По умолчанию dry-run."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--source",
            type=str,
            default="",
            help="Папка с фото (рекурсивно). По умолчанию frontend/public/Ринго.",
        )
        parser.add_argument(
            "--report",
            type=str,
            default="",
            help="Путь JSON-отчёта (по умолчанию backend/reports/product_photos_by_code.json).",
        )
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Записать изображения в БД. Без флага — только dry-run.",
        )
        parser.add_argument(
            "--i-understand-apply",
            action="store_true",
            help="Обязательное подтверждение для --apply.",
        )
        parser.add_argument(
            "--append-gallery",
            action="store_true",
            help="Добавлять фото к товарам, у которых уже есть изображения (main не трогаем).",
        )
        parser.add_argument(
            "--replace-existing",
            action="store_true",
            help="Удалить текущие фото товара и загрузить заново. Только с --apply.",
        )

    def handle(self, *args, **options):
        source = Path(options["source"] or _default_source())
        if not source.exists():
            raise CommandError(f"Папка не найдена: {source}")

        apply = bool(options["apply"])
        if apply and not options["i_understand_apply"]:
            raise CommandError(
                "Для записи укажите одновременно --apply и --i-understand-apply. "
                "Сначала выполните dry-run и проверьте JSON-отчёт."
            )
        if options["replace_existing"] and not apply:
            raise CommandError("--replace-existing имеет смысл только вместе с --apply.")

        append_gallery = bool(options["append_gallery"])
        replace_existing = bool(options["replace_existing"])
        if append_gallery and replace_existing:
            raise CommandError("Нельзя совмещать --append-gallery и --replace-existing.")

        report_path = Path(
            options["report"]
            or (Path(settings.BASE_DIR) / "reports" / "product_photos_by_code.json")
        )

        self.stdout.write(f"Источник: {source.resolve()}")
        self.stdout.write(f"Режим: {'APPLY' if apply else 'DRY-RUN'}")

        report = build_plan(
            source,
            append_gallery=append_gallery,
            replace_existing=replace_existing,
        )

        if apply:
            report = apply_plan(
                report,
                replace_existing=replace_existing,
                append_gallery=append_gallery,
            )

        write_report_json(report, report_path)
        self.stdout.write(summarize_report(report))
        self.stdout.write(self.style.SUCCESS(f"Отчёт: {report_path.resolve()}"))

        if not apply:
            self.stdout.write(
                self.style.WARNING(
                    "Изменения в БД не вносились. "
                    "После проверки отчёта: --apply --i-understand-apply"
                )
            )
        elif report.errors:
            self.stdout.write(self.style.ERROR(f"Ошибки APPLY: {len(report.errors)}"))
            for err in report.errors[:20]:
                self.stdout.write(f"  - {err}")
