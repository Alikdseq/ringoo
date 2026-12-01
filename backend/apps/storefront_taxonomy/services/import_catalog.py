"""
Импорт витринной структуры и универсальных правил из CSV исходных категорий.

Идемпотентно: повторный запуск обновляет существующие категории/правила по slug/code.
Не трогает Product.category, цены, остатки, заказы.
Не создаёт правил по Product UUID.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from django.db import transaction

from apps.storefront_taxonomy.models import ClassificationRule, StorefrontCategory
from apps.storefront_taxonomy.services.catalog_definition import (
    STOREFRONT_CATEGORIES,
    TITLE_EXCEPTIONS,
    build_slug_rule_payload,
    build_title_rule_payload,
    decide_source_mapping,
)


class ImportCatalogError(Exception):
    """Критическая ошибка импорта витрины."""


@dataclass
class ImportCounters:
    categories_created: int = 0
    categories_updated: int = 0
    categories_unchanged: int = 0
    rules_created: int = 0
    rules_updated: int = 0
    rules_unchanged: int = 0
    exceptions_created: int = 0
    exceptions_updated: int = 0
    exceptions_unchanged: int = 0
    csv_rows: int = 0
    csv_mapped: int = 0
    csv_mixed: int = 0
    csv_unmapped: int = 0


@dataclass
class ImportReport:
    dry_run: bool
    counters: ImportCounters
    categories: list[dict[str, Any]] = field(default_factory=list)
    rules: list[dict[str, Any]] = field(default_factory=list)
    exceptions: list[dict[str, Any]] = field(default_factory=list)
    csv_mappings: list[dict[str, Any]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        c = self.counters
        return {
            "dry_run": self.dry_run,
            "summary": {
                "csv_rows": c.csv_rows,
                "csv_mapped": c.csv_mapped,
                "csv_mixed": c.csv_mixed,
                "csv_unmapped": c.csv_unmapped,
                "categories_created": c.categories_created,
                "categories_updated": c.categories_updated,
                "categories_unchanged": c.categories_unchanged,
                "rules_created": c.rules_created,
                "rules_updated": c.rules_updated,
                "rules_unchanged": c.rules_unchanged,
                "exceptions_created": c.exceptions_created,
                "exceptions_updated": c.exceptions_updated,
                "exceptions_unchanged": c.exceptions_unchanged,
            },
            "categories": self.categories,
            "rules": self.rules,
            "exceptions": self.exceptions,
            "csv_mappings": self.csv_mappings,
            "notes": self.notes,
        }


def parse_storefront_csv(path: str | Path) -> list[dict[str, Any]]:
    """Читает CSV с разделителем `;` и UTF-8 BOM."""
    csv_path = Path(path)
    if not csv_path.is_file():
        raise ImportCatalogError(f"CSV не найден: {csv_path}")

    rows: list[dict[str, Any]] = []
    with csv_path.open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh, delimiter=";")
        required = {
            "product_count",
            "source_category_path",
            "source_category_title",
            "source_category_slug",
            "source_category_id",
        }
        if reader.fieldnames is None:
            raise ImportCatalogError("CSV без заголовков.")
        missing = required - set(reader.fieldnames)
        if missing:
            raise ImportCatalogError(
                f"В CSV отсутствуют колонки: {', '.join(sorted(missing))}"
            )
        for raw in reader:
            samples = [
                (raw.get(f"sample_{i}") or "").strip()
                for i in range(1, 6)
                if (raw.get(f"sample_{i}") or "").strip()
            ]
            rows.append(
                {
                    "product_count": int(raw.get("product_count") or 0),
                    "source_category_path": (raw.get("source_category_path") or "").strip(),
                    "source_category_title": (raw.get("source_category_title") or "").strip(),
                    "source_category_slug": (raw.get("source_category_slug") or "").strip(),
                    "source_category_id": (raw.get("source_category_id") or "").strip(),
                    "samples": samples,
                }
            )
    return rows


def _upsert_category(
    *,
    slug: str,
    title: str,
    section_type: str,
    sort_order: int,
    parent: StorefrontCategory | None,
    description: str | None,
    dry_run: bool,
    counters: ImportCounters,
    report_rows: list[dict[str, Any]],
) -> StorefrontCategory | None:
    existing = StorefrontCategory.objects.filter(slug=slug).first()
    fields = {
        "title": title,
        "section_type": section_type,
        "sort_order": sort_order,
        "parent": parent,
        "description": description,
        "is_active": True,
    }
    if existing is None:
        counters.categories_created += 1
        report_rows.append({"slug": slug, "title": title, "action": "create"})
        if dry_run:
            return None
        return StorefrontCategory.objects.create(slug=slug, **fields)

    changed = (
        existing.title != title
        or existing.section_type != section_type
        or existing.sort_order != sort_order
        or existing.parent_id != (parent.id if parent else None)
        or (existing.description or None) != (description or None)
        or not existing.is_active
    )
    if not changed:
        counters.categories_unchanged += 1
        report_rows.append({"slug": slug, "title": title, "action": "unchanged"})
        return existing

    counters.categories_updated += 1
    report_rows.append({"slug": slug, "title": title, "action": "update"})
    if dry_run:
        return existing
    for key, value in fields.items():
        setattr(existing, key, value)
    existing.save()
    return existing


def _upsert_rule(
    *,
    code: str,
    title: str,
    priority: int,
    target: StorefrontCategory | None,
    target_slug: str,
    condition_type: str,
    condition_payload: dict[str, Any],
    dry_run: bool,
    counters: ImportCounters,
    report_rows: list[dict[str, Any]],
    counter_kind: str = "rules",
) -> ClassificationRule | None:
    existing = ClassificationRule.objects.filter(code=code).first()
    action_bucket = {
        "rules": (
            "rules_created",
            "rules_updated",
            "rules_unchanged",
        ),
        "exceptions": (
            "exceptions_created",
            "exceptions_updated",
            "exceptions_unchanged",
        ),
    }[counter_kind]

    report_row = {
        "code": code,
        "title": title,
        "target_slug": target_slug,
        "priority": priority,
        "condition_type": condition_type,
        "condition_payload": condition_payload,
    }

    if dry_run and target is None:
        # Категория ещё не существует в dry-run create-пути.
        if existing is None:
            setattr(counters, action_bucket[0], getattr(counters, action_bucket[0]) + 1)
            report_row["action"] = "create"
        else:
            setattr(counters, action_bucket[1], getattr(counters, action_bucket[1]) + 1)
            report_row["action"] = "update"
        report_rows.append(report_row)
        return existing

    if target is None:
        raise ImportCatalogError(
            f"Не найдена витринная категория slug={target_slug} для правила {code}."
        )

    if existing is None:
        setattr(counters, action_bucket[0], getattr(counters, action_bucket[0]) + 1)
        report_row["action"] = "create"
        report_rows.append(report_row)
        if dry_run:
            return None
        return ClassificationRule.objects.create(
            code=code,
            title=title,
            priority=priority,
            storefront_category=target,
            condition_type=condition_type,
            condition_payload=condition_payload,
            schema_version=1,
            is_active=True,
        )

    changed = (
        existing.title != title
        or existing.priority != priority
        or existing.storefront_category_id != target.id
        or existing.condition_type != condition_type
        or existing.condition_payload != condition_payload
        or not existing.is_active
        or existing.schema_version != 1
    )
    if not changed:
        setattr(counters, action_bucket[2], getattr(counters, action_bucket[2]) + 1)
        report_row["action"] = "unchanged"
        report_rows.append(report_row)
        return existing

    setattr(counters, action_bucket[1], getattr(counters, action_bucket[1]) + 1)
    report_row["action"] = "update"
    report_rows.append(report_row)
    if dry_run:
        return existing
    existing.title = title
    existing.priority = priority
    existing.storefront_category = target
    existing.condition_type = condition_type
    existing.condition_payload = condition_payload
    existing.schema_version = 1
    existing.is_active = True
    existing.save()
    return existing


def _ensure_categories(
    *,
    dry_run: bool,
    counters: ImportCounters,
    report_rows: list[dict[str, Any]],
) -> dict[str, StorefrontCategory]:
    """Создаёт/обновляет дерево. Parent создаётся до children (топологический порядок)."""
    by_slug: dict[str, StorefrontCategory] = {}
    pending = list(STOREFRONT_CATEGORIES)
    # Несколько проходов на случай parent_slug.
    guard = 0
    while pending:
        guard += 1
        if guard > len(STOREFRONT_CATEGORIES) + 5:
            raise ImportCatalogError("Цикл или отсутствующий parent в STOREFRONT_CATEGORIES.")
        next_pending = []
        progress = False
        for cat_def in pending:
            parent = None
            if cat_def.parent_slug:
                parent = by_slug.get(cat_def.parent_slug)
                if parent is None and not dry_run:
                    # В dry-run parent может быть «виртуальным».
                    existing_parent = StorefrontCategory.objects.filter(
                        slug=cat_def.parent_slug
                    ).first()
                    if existing_parent is None and cat_def.parent_slug not in {
                        c.slug for c in STOREFRONT_CATEGORIES
                    }:
                        raise ImportCatalogError(
                            f"Неизвестный parent_slug={cat_def.parent_slug} "
                            f"для {cat_def.slug}."
                        )
                    if existing_parent is None:
                        next_pending.append(cat_def)
                        continue
                    parent = existing_parent
                elif parent is None and dry_run:
                    # Parent ещё не создан в этом проходе.
                    if any(c.slug == cat_def.parent_slug for c in pending):
                        next_pending.append(cat_def)
                        continue
                    parent = StorefrontCategory.objects.filter(
                        slug=cat_def.parent_slug
                    ).first()

            obj = _upsert_category(
                slug=cat_def.slug,
                title=cat_def.title,
                section_type=cat_def.section_type,
                sort_order=cat_def.sort_order,
                parent=parent,
                description=cat_def.description,
                dry_run=dry_run,
                counters=counters,
                report_rows=report_rows,
            )
            if obj is not None:
                by_slug[cat_def.slug] = obj
            elif dry_run:
                # Плейсхолдер не нужен — правила ссылаются по slug из БД/отчёта.
                existing = StorefrontCategory.objects.filter(slug=cat_def.slug).first()
                if existing is not None:
                    by_slug[cat_def.slug] = existing
            progress = True
        pending = next_pending
        if not progress and pending:
            raise ImportCatalogError(
                "Не удалось разрешить parent для: "
                + ", ".join(c.slug for c in pending)
            )

    # Догружаем из БД для dry-run / уже существовавших.
    for cat_def in STOREFRONT_CATEGORIES:
        if cat_def.slug not in by_slug:
            existing = StorefrontCategory.objects.filter(slug=cat_def.slug).first()
            if existing is not None:
                by_slug[cat_def.slug] = existing
    return by_slug


def run_storefront_import(
    *,
    csv_path: str | Path,
    dry_run: bool = False,
) -> ImportReport:
    """
    Импортирует витринные категории + правила + title-исключения из CSV.

    Алгоритм:
    1. Upsert StorefrontCategory из STOREFRONT_CATEGORIES (идемпотентно по slug).
    2. Парсинг CSV; для каждой исходной категории — decide_source_mapping.
    3. Группировка source_category_slug по target → правило onec_category_slug.
    4. Upsert TITLE_EXCEPTIONS как title_contains (выше slug-правил по priority).
       PATH_RULES из catalog_definition используются только для маппинга CSV-строк,
       не как ClassificationRule (сегменты title_path требуют точного совпадения).
    """
    rows = parse_storefront_csv(csv_path)
    counters = ImportCounters(csv_rows=len(rows))
    report = ImportReport(dry_run=dry_run, counters=counters)

    def _body() -> ImportReport:
        cats_by_slug = _ensure_categories(
            dry_run=dry_run,
            counters=counters,
            report_rows=report.categories,
        )

        slugs_by_target: dict[str, list[str]] = {}
        for row in rows:
            decision = decide_source_mapping(
                path=row["source_category_path"],
                title=row["source_category_title"],
                slug=row["source_category_slug"],
                samples=row["samples"],
            )
            mapping_row = {
                "source_category_slug": row["source_category_slug"],
                "source_category_path": row["source_category_path"],
                "product_count": row["product_count"],
                "target_slug": decision.target_slug,
                "matched_path_rule": decision.matched_path_rule,
                "is_mixed": decision.is_mixed,
                "notes": decision.notes,
            }
            report.csv_mappings.append(mapping_row)

            if decision.is_mixed:
                counters.csv_mixed += 1
                # Смешанные папки: без slug-правила на всю Category.
                continue
            if not decision.target_slug:
                counters.csv_unmapped += 1
                continue
            counters.csv_mapped += 1
            if row["source_category_slug"]:
                slugs_by_target.setdefault(decision.target_slug, []).append(
                    row["source_category_slug"]
                )

        # Title exceptions first in report (высокий приоритет в классификаторе).
        for exc in TITLE_EXCEPTIONS:
            _upsert_rule(
                code=exc.code,
                title=exc.title,
                priority=exc.priority,
                target=cats_by_slug.get(exc.target_slug),
                target_slug=exc.target_slug,
                condition_type=ClassificationRule.CONDITION_TITLE_CONTAINS,
                condition_payload=build_title_rule_payload(
                    list(exc.contains), match=exc.match
                ),
                dry_run=dry_run,
                counters=counters,
                report_rows=report.exceptions,
                counter_kind="exceptions",
            )

        # Slug-группы из CSV (точный match исходной Category.slug).
        for target_slug, slugs in sorted(slugs_by_target.items()):
            code = f"import-slug-{target_slug}"
            _upsert_rule(
                code=code,
                title=f"CSV slug-группа → {target_slug}",
                priority=150,
                target=cats_by_slug.get(target_slug),
                target_slug=target_slug,
                condition_type=ClassificationRule.CONDITION_ONEC_CATEGORY_SLUG,
                condition_payload=build_slug_rule_payload(slugs, mode="exact"),
                dry_run=dry_run,
                counters=counters,
                report_rows=report.rules,
                counter_kind="rules",
            )

        report.notes.append(
            "Product UUID в condition_payload не используются."
        )
        report.notes.append(
            "Product.category / Category.onec_code / заказы / оплаты не изменяются."
        )
        return report

    if dry_run:
        return _body()
    with transaction.atomic():
        return _body()


def format_import_summary(report: ImportReport | dict[str, Any]) -> str:
    data = report.to_dict() if isinstance(report, ImportReport) else report
    s = data["summary"]
    mode = "DRY-RUN" if data.get("dry_run") else "APPLY"
    lines = [
        f"Storefront import ({mode})",
        f"  csv_rows: {s['csv_rows']}",
        f"  csv_mapped: {s['csv_mapped']} (mixed={s['csv_mixed']}, unmapped={s['csv_unmapped']})",
        f"  categories: +{s['categories_created']} ~{s['categories_updated']} ={s['categories_unchanged']}",
        f"  rules: +{s['rules_created']} ~{s['rules_updated']} ={s['rules_unchanged']}",
        f"  exceptions: +{s['exceptions_created']} ~{s['exceptions_updated']} ={s['exceptions_unchanged']}",
    ]
    return "\n".join(lines)
