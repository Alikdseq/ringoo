"""Импорт legacy-видео и фото галереи из frontend/public в модели content."""

from pathlib import Path

from django.core.management.base import BaseCommand

from apps.content.static_site_assets import import_legacy_video_reviews, import_static_page_gallery


class Command(BaseCommand):
    help = (
        "Импортирует видео из public/otzivi в VideoReview и фото из public/magazins "
        "в PageGalleryImage (идемпотентно)."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--public-root",
            default="",
            help="Корень frontend/public (иначе RINGOO_PUBLIC_CATALOG_ROOT)",
        )
        parser.add_argument(
            "--videos-only",
            action="store_true",
            help="Только видеоотзывы",
        )
        parser.add_argument(
            "--gallery-only",
            action="store_true",
            help="Только галерея страниц",
        )

    def handle(self, *args, **options):
        root = options.get("public_root") or None
        public_root = Path(root) if root else None
        do_videos = not options["gallery_only"]
        do_gallery = not options["videos_only"]

        if do_videos:
            result = import_legacy_video_reviews(public_root=public_root)
            self.stdout.write(
                self.style.SUCCESS(
                    f"VideoReview: created={len(result['created'])} "
                    f"skipped={len(result['skipped'])} errors={len(result['errors'])}"
                )
            )
            for err in result["errors"]:
                self.stderr.write(self.style.ERROR(err))

        if do_gallery:
            result = import_static_page_gallery(public_root=public_root)
            self.stdout.write(
                self.style.SUCCESS(
                    f"PageGalleryImage: created={len(result['created'])} "
                    f"skipped={len(result['skipped'])} errors={len(result['errors'])}"
                )
            )
            for err in result["errors"]:
                self.stderr.write(self.style.ERROR(err))
