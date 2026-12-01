"""Импорт уже размещённых public-ассетов в модели VideoReview / PageGalleryImage."""

from __future__ import annotations

import json
from pathlib import Path

from django.conf import settings
from django.core.files.base import ContentFile

from apps.content.models import PageGalleryImage, VideoReview


def _public_root(explicit: Path | str | None = None) -> Path:
    if explicit:
        return Path(explicit)
    return Path(getattr(settings, "RINGOO_PUBLIC_CATALOG_ROOT", settings.BASE_DIR.parent / "frontend" / "public"))


def import_legacy_video_reviews(*, public_root: Path | str | None = None) -> dict:
    """
    Копирует видео из frontend/public/otzivi в VideoReview (идемпотентно по title=legacy:...).
    """
    root = _public_root(public_root)
    otzivi = root / "otzivi"
    created: list[str] = []
    skipped: list[str] = []
    errors: list[str] = []

    if not otzivi.is_dir():
        return {
            "created": created,
            "skipped": skipped,
            "errors": [f"Каталог не найден: {otzivi}"],
        }

    for path in sorted(otzivi.iterdir()):
        if not path.is_file():
            continue
        if path.suffix.lower() not in VideoReview.ALLOWED_VIDEO_EXTENSIONS:
            continue
        marker = f"legacy:otzivi/{path.name}"
        if VideoReview.objects.filter(title=marker).exists():
            skipped.append(marker)
            continue
        size = path.stat().st_size
        if size > VideoReview.MAX_VIDEO_BYTES:
            errors.append(
                f"{path.name}: файл больше {VideoReview.MAX_VIDEO_BYTES // (1024 * 1024)} МБ"
            )
            continue
        try:
            data = path.read_bytes()
            vr = VideoReview(
                title=marker,
                author_name="Покупатель",
                city="",
                quote="Реальный отзыв из магазина — смотрите видео.",
                sort_order=0,
                is_active=True,
            )
            vr.video.save(path.name, ContentFile(data), save=False)
            vr.full_clean()
            vr.save()
            created.append(str(vr.pk))
        except Exception as exc:  # noqa: BLE001 — отчёт импорта
            errors.append(f"{path.name}: {exc}")

    return {"created": created, "skipped": skipped, "errors": errors}


def import_static_page_gallery(*, public_root: Path | str | None = None) -> dict:
    """
    Копирует фото из frontend/public/magazins в PageGalleryImage (stores_hero).
    Идемпотентно по alt_text=legacy:magazins/...
    """
    root = _public_root(public_root)
    magazins = root / "magazins"
    created: list[str] = []
    skipped: list[str] = []
    errors: list[str] = []

    if not magazins.is_dir():
        return {
            "created": created,
            "skipped": skipped,
            "errors": [f"Каталог не найден: {magazins}"],
        }

    urls: list[str] = []
    manifest = magazins / "manifest.json"
    if manifest.is_file():
        try:
            payload = json.loads(manifest.read_text(encoding="utf-8"))
            raw = payload.get("images") if isinstance(payload, dict) else None
            if isinstance(raw, list):
                urls = [str(u) for u in raw if isinstance(u, str)]
        except Exception as exc:  # noqa: BLE001
            errors.append(f"manifest.json: {exc}")

    if not urls:
        for path in sorted(magazins.iterdir()):
            if path.is_file() and path.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp", ".gif"}:
                urls.append(f"/magazins/{path.name}")

    for index, url in enumerate(urls):
        rel = url.lstrip("/").replace("\\", "/")
        if not rel.startswith("magazins/"):
            errors.append(f"Пропуск неожиданного пути: {url}")
            continue
        path = root / Path(*rel.split("/"))
        marker = f"legacy:{rel}"
        if PageGalleryImage.objects.filter(
            placement=PageGalleryImage.PLACEMENT_STORES_HERO,
            alt_text=marker,
        ).exists():
            skipped.append(marker)
            continue
        if not path.is_file():
            errors.append(f"Файл не найден: {path}")
            continue
        try:
            data = path.read_bytes()
            row = PageGalleryImage(
                placement=PageGalleryImage.PLACEMENT_STORES_HERO,
                alt_text=marker,
                sort_order=index,
                is_active=True,
            )
            row.image.save(path.name, ContentFile(data), save=False)
            row.save()
            created.append(str(row.pk))
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{path.name}: {exc}")

    return {"created": created, "skipped": skipped, "errors": errors}
