"""
Одноразовая загрузка дерева категорий (+ stub-товары) в изолированный стенд
из CSV storefront_source_categories_*.csv.

НЕ для Production. Не меняет существующие файлы проекта кроме создания записей в БД,
на которую указывает текущий DATABASES['default'].

Родители без собственной строки CSV создаются как промежуточные узлы path
с детерминированным UUID (uuid5 от полного path) — это реконструкция иерархии
из path CSV, не выдуманные названия.
"""

from __future__ import annotations

import csv
import hashlib
import uuid
from decimal import Decimal
from pathlib import Path

def _uuid5(name: str) -> uuid.UUID:
    return uuid.uuid5(uuid.NAMESPACE_URL, f"ringoo-catalog-verify:{name}")


def _unique_slug(base: str, used: set[str]) -> str:
    from django.utils.text import slugify

    raw = slugify(base, allow_unicode=False) or "cat"
    raw = raw[:200]
    candidate = raw
    n = 2
    while candidate in used:
        suffix = f"-{n}"
        candidate = (raw[: 200 - len(suffix)]) + suffix
        n += 1
    used.add(candidate)
    return candidate


def load_csv(csv_path: Path, *, create_stub_products: bool = True) -> dict:
    from django.db import transaction
    from django.utils.text import slugify
    from apps.products.models import Category, Product

    rows = list(csv.DictReader(csv_path.open("r", encoding="utf-8-sig", newline=""), delimiter=";"))
    used_slugs: set[str] = set(Category.objects.values_list("slug", flat=True))
    path_to_cat: dict[tuple[str, ...], Category] = {}

    # Collect all path prefixes
    all_prefixes: list[tuple[str, ...]] = []
    leaf_rows: list[tuple[tuple[str, ...], dict]] = []
    for r in rows:
        parts = tuple(p.strip() for p in (r.get("source_category_path") or "").split(" / ") if p.strip())
        if not parts:
            continue
        for i in range(1, len(parts) + 1):
            pref = parts[:i]
            if pref not in all_prefixes:
                all_prefixes.append(pref)
        leaf_rows.append((parts, r))

    # Topological: shorter paths first
    all_prefixes.sort(key=lambda p: (len(p), p))

    created_cats = 0
    updated_cats = 0

    with transaction.atomic():
        for pref in all_prefixes:
            title = pref[-1]
            parent = path_to_cat.get(pref[:-1]) if len(pref) > 1 else None
            # Prefer leaf CSV id/slug when this prefix is an exact leaf row
            leaf = next((r for parts, r in leaf_rows if parts == pref), None)
            if leaf:
                cat_id = uuid.UUID(leaf["source_category_id"])
                slug = (leaf.get("source_category_slug") or "").strip() or _unique_slug(title, used_slugs)
                if slug not in used_slugs:
                    used_slugs.add(slug)
                onec = slug if slug.startswith("00-") or slug[:1].isdigit() else None
                # better: use slug as onec_code when looks like 1C code
                if leaf.get("source_category_slug"):
                    onec = leaf["source_category_slug"][:64]
            else:
                cat_id = _uuid5("/".join(pref))
                slug = _unique_slug("-".join(pref)[-80:], used_slugs)
                onec = f"SYN-{hashlib.sha1('/'.join(pref).encode()).hexdigest()[:12]}"

            existing = Category.objects.filter(id=cat_id).first()
            if existing is None and leaf:
                # slug collision with different id
                existing = Category.objects.filter(slug=slug).first()

            if existing is None:
                Category.objects.create(
                    id=cat_id,
                    title=title,
                    slug=slug,
                    onec_code=onec,
                    parent=parent,
                    is_active=True,
                    sort_order=0,
                )
                created_cats += 1
                cat = Category.objects.get(id=cat_id)
            else:
                changed = False
                if existing.title != title:
                    existing.title = title
                    changed = True
                if existing.parent_id != (parent.id if parent else None):
                    existing.parent = parent
                    changed = True
                if onec and not existing.onec_code:
                    existing.onec_code = onec
                    changed = True
                if changed:
                    existing.save()
                    updated_cats += 1
                cat = existing
            path_to_cat[pref] = cat

        stub_created = 0
        used_product_slugs: set[str] = set(Product.objects.values_list("slug", flat=True))
        if create_stub_products:
            for parts, r in leaf_rows:
                cat = path_to_cat[parts]
                n = int(r.get("product_count") or 0)
                existing_n = Product.objects.filter(
                    category=cat, title__startswith="[verify-stub]"
                ).count()
                need = max(0, n - existing_n)
                for i in range(need):
                    idx = existing_n + i + 1
                    pid = _uuid5(f"product:{cat.id}:{idx}")
                    if Product.objects.filter(id=pid).exists():
                        continue
                    Product.objects.create(
                        id=pid,
                        title=f"[verify-stub] {cat.title} #{idx}",
                        slug=_unique_slug(f"verify-{cat.slug}-{idx}", used_product_slugs),
                        price=Decimal("1.00"),
                        category=cat,
                        is_active=True,
                        onec_code=f"STUB-{str(pid)[:12]}",
                    )
                    stub_created += 1

    return {
        "csv_rows": len(rows),
        "categories_total": Category.objects.count(),
        "categories_created": created_cats,
        "categories_updated": updated_cats,
        "products_total": Product.objects.count(),
        "stub_products_created": stub_created,
    }


if __name__ == "__main__":
    import os
    import django

    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.development")
    django.setup()
    default = Path(r"C:\Users\Алихан\storefront_source_categories_20261119.csv")
    import sys

    path = Path(sys.argv[1]) if len(sys.argv) > 1 else default
    print(load_csv(path))
