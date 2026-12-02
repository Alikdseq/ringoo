"""Тесты сопоставления и импорта фото по Product.onec_code."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path

import pytest
from django.core.files.base import ContentFile
from django.core.management import call_command
from PIL import Image

from apps.products.models import Category, Product, ProductImage
from apps.products.services.product_photo_by_code import (
    apply_plan,
    build_plan,
    parse_filename,
)


def _jpeg_bytes(color=(10, 20, 30), size=(40, 40)) -> bytes:
    im = Image.new("RGB", size, color)
    buf = BytesIO()
    im.save(buf, format="JPEG", quality=90)
    return buf.getvalue()


@pytest.mark.parametrize(
    "name,code,seq,err",
    [
        ("00-00036006.jpg", "00-00036006", 0, None),
        ("00-00036006 (2).jpg", "00-00036006", 2, None),
        ("00-00036006 (3).JPG", "00-00036006", 3, None),
        ("00034998.png", "00034998", 0, None),
        ("123456_1.webp", "123456", 1, None),
        ("PHOTO-2026-10-06-16-26-00.jpg", None, 0, "unrecognized_filename"),
        ("readme.txt", None, 0, "unrecognized_filename"),
    ],
)
def test_parse_filename(tmp_path: Path, name: str, code: str | None, seq: int, err: str | None):
    p = tmp_path / name
    p.write_bytes(b"x")
    parsed = parse_filename(p)
    assert parsed.code == code
    assert parsed.sequence == seq
    assert parsed.parse_error == err


@pytest.mark.django_db
def test_dry_run_and_apply_assigns_main_and_gallery(tmp_path: Path):
    cat = Category.objects.create(title="T", slug="t-photo-import")
    product = Product.objects.create(
        title="Phone X",
        slug="phone-x-photo-import",
        sku="SKU-PHOTO-1",
        onec_code="00-00036006",
        price="1000.00",
        category=cat,
    )

    src = tmp_path / "photos"
    src.mkdir()
    (src / "00-00036006.jpg").write_bytes(_jpeg_bytes((255, 0, 0)))
    (src / "00-00036006 (2).jpg").write_bytes(_jpeg_bytes((0, 255, 0)))
    (src / "PHOTO-2026-01-01.jpg").write_bytes(_jpeg_bytes((0, 0, 255)))
    (src / "00-99999999.jpg").write_bytes(_jpeg_bytes((1, 1, 1)))

    report = build_plan(src)
    assert report.files_found == 4
    assert report.files_valid_images == 4
    assert report.unparsed_files == 1
    assert report.products_missing == 1
    assert len(report.plans_assign) == 1
    plan = report.plans_assign[0]
    assert plan.onec_code == "00-00036006"
    assert plan.images[0].role == "main"
    assert plan.images[1].role == "gallery"
    assert ProductImage.objects.filter(product=product).count() == 0

    applied = apply_plan(report)
    assert applied.applied_main == 1
    assert applied.applied_gallery == 1
    imgs = list(ProductImage.objects.filter(product=product).order_by("sort_order"))
    assert len(imgs) == 2
    assert imgs[0].is_main is True
    assert imgs[1].is_main is False
    assert "00-00036006.jpg" in (imgs[0].alt_text or "")
    assert imgs[0].image.name.endswith(".webp")


@pytest.mark.django_db
def test_skip_existing_without_flags(tmp_path: Path):
    cat = Category.objects.create(title="T2", slug="t-photo-import-2")
    product = Product.objects.create(
        title="Phone Y",
        slug="phone-y-photo-import",
        sku="SKU-PHOTO-2",
        onec_code="00-00000081",
        price="500.00",
        category=cat,
    )
    existing = ProductImage(product=product, is_main=True, sort_order=0, alt_text="old")
    existing.image.save("old.webp", ContentFile(_jpeg_bytes()), save=True)

    src = tmp_path / "photos"
    src.mkdir()
    (src / "00-00000081.jpg").write_bytes(_jpeg_bytes((9, 9, 9)))

    report = build_plan(src)
    assert len(report.plans_skip_existing) == 1
    assert len(report.plans_assign) == 0
    assert ProductImage.objects.filter(product=product).count() == 1


@pytest.mark.django_db
def test_management_command_dry_run_default(tmp_path: Path, capsys):
    cat = Category.objects.create(title="T3", slug="t-photo-import-3")
    Product.objects.create(
        title="Phone Z",
        slug="phone-z-photo-import",
        sku="SKU-PHOTO-3",
        onec_code="00-00001860",
        price="700.00",
        category=cat,
    )
    src = tmp_path / "photos"
    src.mkdir()
    (src / "00-00001860.jpg").write_bytes(_jpeg_bytes())
    report_path = tmp_path / "out.json"

    call_command(
        "import_product_photos_by_code",
        source=str(src),
        report=str(report_path),
    )
    out = capsys.readouterr().out
    assert "DRY-RUN" in out or "dry_run" in out or "не вносились" in out
    assert report_path.exists()
    assert ProductImage.objects.count() == 0
