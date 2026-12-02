"""
Массовое сопоставление фотографий с Product по точному Product.onec_code.

Имена файлов (примеры):
  00-00036006.jpg
  00-00036006 (2).jpg
  00034998.png
  123456_1.webp

Правила:
- только точное совпадение onec_code (без fuzzy / title / brand);
- суффиксы « (N)» / «_N» — дополнительные фото той же карточки;
- PHOTO-* и нераспознанные имена → manual_review, без автозагрузки;
- существующие изображения по умолчанию не трогаем.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from django.core.files.base import ContentFile
from django.db import transaction
from django.db.models import Count
from django.utils import timezone

from apps.products.models import Product, ProductImage
from apps.products.services.image_pipeline import validate_image_bytes, bytes_to_webp_on_white

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"}

# Код 1С: цифры, опционально с дефисами (00-00036006, 00034998).
_CODE_RE = re.compile(
    r"^(?P<code>\d+(?:-\d+)*)(?:\s*\((?P<paren>\d+)\))?(?:_(?P<under>\d+))?$",
    re.UNICODE,
)

# Маркер источника в alt_text — для идемпотентности повторных запусков.
_SRC_ALT_RE = re.compile(r"\[src:(?P<name>[^\]]+)\]")


@dataclass(frozen=True)
class ParsedPhoto:
    path: Path
    filename: str
    code: str | None
    sequence: int
    parse_error: str | None = None


@dataclass
class PlannedImage:
    path: str
    filename: str
    sequence: int
    role: str  # main | gallery | skip_existing | skip_duplicate
    sha256: str
    bytes_size: int
    width: int | None = None
    height: int | None = None
    format: str | None = None
    valid: bool = True
    validation_error: str | None = None


@dataclass
class ProductPlan:
    onec_code: str
    product_id: str | None
    product_title: str | None
    product_slug: str | None
    existing_images_count: int
    action: str
    images: list[PlannedImage] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


@dataclass
class ImportReport:
    source: str
    mode: str
    generated_at: str
    files_found: int = 0
    files_valid_images: int = 0
    files_invalid: int = 0
    codes_parsed: int = 0
    products_matched: int = 0
    products_missing: int = 0
    ambiguous_codes: int = 0
    unparsed_files: int = 0
    would_set_main: int = 0
    would_add_gallery: int = 0
    would_skip_existing: int = 0
    applied_main: int = 0
    applied_gallery: int = 0
    applied_skipped: int = 0
    plans_assign: list[ProductPlan] = field(default_factory=list)
    plans_skip_existing: list[ProductPlan] = field(default_factory=list)
    plans_missing_product: list[ProductPlan] = field(default_factory=list)
    ambiguous: list[dict[str, Any]] = field(default_factory=list)
    unparsed: list[dict[str, Any]] = field(default_factory=list)
    invalid_files: list[dict[str, Any]] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        return d


def iter_image_files(root: Path) -> list[Path]:
    if not root.exists():
        raise FileNotFoundError(f"Source folder not found: {root}")
    files: list[Path] = []
    for p in sorted(root.rglob("*")):
        if not p.is_file():
            continue
        if p.name.startswith("."):
            continue
        if p.suffix.lower() not in IMAGE_EXT:
            continue
        files.append(p)
    return files


def parse_filename(path: Path) -> ParsedPhoto:
    stem = path.stem.strip()
    m = _CODE_RE.match(stem)
    if not m:
        return ParsedPhoto(
            path=path,
            filename=path.name,
            code=None,
            sequence=0,
            parse_error="unrecognized_filename",
        )
    code = m.group("code")
    paren = m.group("paren")
    under = m.group("under")
    if paren and under:
        return ParsedPhoto(
            path=path,
            filename=path.name,
            code=None,
            sequence=0,
            parse_error="ambiguous_suffix",
        )
    # Базовый файл → 0; «(2)» / «_2» → 2. Сортировка: меньше sequence раньше.
    if paren:
        sequence = int(paren)
    elif under:
        sequence = int(under)
    else:
        sequence = 0
    return ParsedPhoto(path=path, filename=path.name, code=code, sequence=sequence)


def _file_meta(path: Path) -> PlannedImage:
    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    planned = PlannedImage(
        path=str(path),
        filename=path.name,
        sequence=0,
        role="gallery",
        sha256=digest,
        bytes_size=len(raw),
    )
    try:
        from io import BytesIO

        from PIL import Image

        validate_image_bytes(raw)
        im = Image.open(BytesIO(raw))
        im.load()
        planned.width, planned.height = im.size
        planned.format = (im.format or "").upper() or None
        planned.valid = True
    except Exception as exc:  # noqa: BLE001 — отчёт dry-run
        planned.valid = False
        planned.validation_error = str(exc)[:300]
    return planned


def _existing_src_names(product: Product) -> set[str]:
    names: set[str] = set()
    for img in product.images.all():
        alt = img.alt_text or ""
        m = _SRC_ALT_RE.search(alt)
        if m:
            names.add(m.group("name"))
    return names


def build_plan(
    source: Path,
    *,
    append_gallery: bool = False,
    replace_existing: bool = False,
) -> ImportReport:
    """
    DRY-RUN план. Не пишет в БД.

    replace_existing — запрещён по умолчанию; если True, заменяет только при apply
    (в плане помечает как would_replace — но apply всё равно требует флаг).
    append_gallery — добавить кадры к товарам, у которых уже есть фото, не трогая main.
    """
    report = ImportReport(
        source=str(source.resolve()),
        mode="dry_run",
        generated_at=timezone.now().isoformat(),
    )
    files = iter_image_files(source)
    report.files_found = len(files)

    by_code: dict[str, list[ParsedPhoto]] = defaultdict(list)
    meta_by_path: dict[Path, PlannedImage] = {}
    for path in files:
        parsed = parse_filename(path)
        meta = _file_meta(path)
        meta_by_path[path] = meta
        if not meta.valid:
            report.files_invalid += 1
            report.invalid_files.append(
                {
                    "filename": path.name,
                    "path": str(path),
                    "error": meta.validation_error,
                }
            )
            continue
        report.files_valid_images += 1
        if parsed.code is None:
            report.unparsed_files += 1
            report.unparsed.append(
                {
                    "filename": path.name,
                    "path": str(path),
                    "reason": parsed.parse_error or "unrecognized_filename",
                }
            )
            continue
        by_code[parsed.code].append(parsed)

    report.codes_parsed = len(by_code)

    # Заранее подтянуть товары по кодам.
    codes = list(by_code.keys())
    products = list(Product.objects.filter(onec_code__in=codes))
    by_onec: dict[str, list[Product]] = defaultdict(list)
    for p in products:
        by_onec[str(p.onec_code)].append(p)

    # Annotate image counts
    counts = {
        str(row["id"]): row["n"]
        for row in Product.objects.filter(onec_code__in=codes)
        .annotate(n=Count("images"))
        .values("id", "n")
    }

    for code in sorted(by_code.keys()):
        parsed_list = sorted(by_code[code], key=lambda x: (x.sequence, x.filename.lower()))
        hits = by_onec.get(code, [])
        if len(hits) > 1:
            report.ambiguous_codes += 1
            report.ambiguous.append(
                {
                    "onec_code": code,
                    "product_ids": [str(p.id) for p in hits],
                    "titles": [p.title for p in hits],
                    "files": [p.filename for p in parsed_list],
                }
            )
            continue
        if len(hits) == 0:
            report.products_missing += 1
            plan = ProductPlan(
                onec_code=code,
                product_id=None,
                product_title=None,
                product_slug=None,
                existing_images_count=0,
                action="missing_product",
                notes=["Точное совпадение Product.onec_code не найдено."],
            )
            for parsed in parsed_list:
                meta = meta_by_path[parsed.path]
                meta.sequence = parsed.sequence
                meta.role = "skip_existing"
                plan.images.append(meta)
            report.plans_missing_product.append(plan)
            continue

        product = hits[0]
        existing_n = int(counts.get(str(product.id), product.images.count()))
        report.products_matched += 1

        if existing_n > 0 and not append_gallery and not replace_existing:
            plan = ProductPlan(
                onec_code=code,
                product_id=str(product.id),
                product_title=product.title,
                product_slug=product.slug,
                existing_images_count=existing_n,
                action="skip_existing",
                notes=[
                    "У товара уже есть изображения. "
                    "По умолчанию не заменяем. "
                    "Для добавления галереи без смены main: --append-gallery. "
                    "Для замены — только с --replace-existing (осторожно)."
                ],
            )
            for parsed in parsed_list:
                meta = meta_by_path[parsed.path]
                meta.sequence = parsed.sequence
                meta.role = "skip_existing"
                plan.images.append(meta)
            report.would_skip_existing += 1
            report.plans_skip_existing.append(plan)
            continue

        plan = ProductPlan(
            onec_code=code,
            product_id=str(product.id),
            product_title=product.title,
            product_slug=product.slug,
            existing_images_count=existing_n,
            action="assign" if existing_n == 0 else ("append_gallery" if append_gallery else "replace"),
        )
        existing_srcs = _existing_src_names(product)
        for idx, parsed in enumerate(parsed_list):
            meta = meta_by_path[parsed.path]
            meta.sequence = parsed.sequence
            if parsed.filename in existing_srcs and not replace_existing:
                meta.role = "skip_duplicate"
                plan.notes.append(f"Уже импортирован ранее: {parsed.filename}")
                plan.images.append(meta)
                continue
            if existing_n == 0 and idx == 0:
                meta.role = "main"
                report.would_set_main += 1
            elif replace_existing and idx == 0:
                meta.role = "main"
                report.would_set_main += 1
                plan.notes.append("replace_existing: текущие фото будут удалены при APPLY.")
            else:
                meta.role = "gallery"
                report.would_add_gallery += 1
            plan.images.append(meta)
        report.plans_assign.append(plan)

    return report


def apply_plan(
    report: ImportReport,
    *,
    replace_existing: bool = False,
    append_gallery: bool = False,
) -> ImportReport:
    """
    APPLY: создаёт ProductImage через тот же ImageField/upload_to, что и админка.
    Конвертация — существующий bytes_to_webp_on_white.
    """
    report.mode = "apply"
    if replace_existing and not append_gallery:
        # replace_existing обрабатывается только для планов assign с action replace
        pass

    for plan in list(report.plans_assign):
        if not plan.product_id:
            continue
        try:
            product = Product.objects.get(pk=plan.product_id)
        except Product.DoesNotExist:
            report.errors.append(f"Product disappeared: {plan.onec_code} / {plan.product_id}")
            continue

        with transaction.atomic():
            if plan.action == "replace" and replace_existing:
                product.images.all().delete()
                plan.existing_images_count = 0

            max_sort = (
                product.images.order_by("-sort_order").values_list("sort_order", flat=True).first()
            )
            next_sort = int(max_sort or 0) + 1 if plan.action == "append_gallery" else 0
            existing_srcs = _existing_src_names(product)
            has_main = product.images.filter(is_main=True).exists()

            for img in plan.images:
                if img.role in ("skip_existing", "skip_duplicate") or not img.valid:
                    report.applied_skipped += 1
                    continue
                if img.filename in existing_srcs and not replace_existing:
                    report.applied_skipped += 1
                    continue
                raw = Path(img.path).read_bytes()
                webp = bytes_to_webp_on_white(raw)
                is_main = img.role == "main" and (not has_main or replace_existing)
                if is_main and has_main and replace_existing:
                    product.images.filter(is_main=True).update(is_main=False)
                    has_main = False
                alt = f"{product.title} [src:{img.filename}]"[:255]
                pi = ProductImage(
                    product=product,
                    color=None,
                    is_main=is_main,
                    alt_text=alt,
                    sort_order=next_sort,
                )
                pi.image.save(f"{plan.onec_code}_{next_sort:02d}.webp", ContentFile(webp), save=True)
                next_sort += 1
                if is_main:
                    has_main = True
                    report.applied_main += 1
                else:
                    report.applied_gallery += 1

    return report


def write_report_json(report: ImportReport, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")


def summarize_report(report: ImportReport) -> str:
    lines = [
        f"mode={report.mode}",
        f"source={report.source}",
        f"files_found={report.files_found}",
        f"files_valid_images={report.files_valid_images}",
        f"files_invalid={report.files_invalid}",
        f"codes_parsed={report.codes_parsed}",
        f"products_matched={report.products_matched}",
        f"products_missing={report.products_missing}",
        f"ambiguous_codes={report.ambiguous_codes}",
        f"unparsed_files={report.unparsed_files}",
        f"would_set_main={report.would_set_main}",
        f"would_add_gallery={report.would_add_gallery}",
        f"would_skip_existing={report.would_skip_existing}",
        f"assign_plans={len(report.plans_assign)}",
        f"skip_existing_plans={len(report.plans_skip_existing)}",
        f"missing_product_plans={len(report.plans_missing_product)}",
    ]
    if report.mode == "apply":
        lines.extend(
            [
                f"applied_main={report.applied_main}",
                f"applied_gallery={report.applied_gallery}",
                f"applied_skipped={report.applied_skipped}",
                f"errors={len(report.errors)}",
            ]
        )
    return "\n".join(lines)
