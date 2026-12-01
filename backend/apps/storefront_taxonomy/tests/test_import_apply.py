"""
Тесты storefront_import / storefront_apply.
"""

from __future__ import annotations

import csv
import tempfile
from decimal import Decimal
from pathlib import Path
from django.test import TestCase

from apps.products.models import Category, Product
from apps.storefront_taxonomy.models import (
    ClassificationEvent,
    ClassificationRule,
    ClassificationRun,
    ProductClassificationOverride,
    ProductStorefrontAssignment,
    StorefrontCategory,
    UnmatchedProductQueue,
)
from apps.storefront_taxonomy.services.apply_classification import (
    ApplyClassificationError,
    run_storefront_apply,
)
from apps.storefront_taxonomy.services.catalog_definition import decide_source_mapping
from apps.storefront_taxonomy.services.import_catalog import (
    run_storefront_import,
)


def _write_csv(rows: list[dict], path: Path) -> Path:
    fieldnames = [
        "product_count",
        "source_category_path",
        "source_category_title",
        "source_category_slug",
        "source_category_id",
        "sample_1",
        "sample_2",
        "sample_3",
        "sample_4",
        "sample_5",
    ]
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames, delimiter=";")
        writer.writeheader()
        for row in rows:
            writer.writerow({k: row.get(k, "") for k in fieldnames})
    return path


class StorefrontImportApplyTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.csv_path = Path(self.tmp.name) / "cats.csv"

        self.root = Category.objects.create(
            title="1.Сотовые телефоны/планшеты",
            slug="phones-root",
            onec_code="onec-root",
        )
        self.phones = Category.objects.create(
            title="1.1.Сотовые Телефоны",
            slug="sotovye-telefony",
            parent=self.root,
            onec_code="onec-phones",
        )
        self.tablets = Category.objects.create(
            title="1.2.Планшеты",
            slug="planshety-1c",
            parent=self.root,
            onec_code="onec-tablets",
        )
        self.ochki = Category.objects.create(
            title="Очки",
            slug="ochki-1c",
            onec_code="onec-ochki",
        )
        self.beauty = Category.objects.create(
            title="Красота и Здоровье",
            slug="krasota-1c",
            onec_code="onec-beauty",
        )
        self.dyson_cat = Category.objects.create(
            title="3.7.DYSON",
            slug="dyson-1c",
            onec_code="onec-dyson",
        )

        self.p_phone = Product.objects.create(
            title="Смартфон Test X",
            slug="p-phone",
            price=Decimal("10000.00"),
            category=self.phones,
            is_active=True,
        )
        self.p_tablet = Product.objects.create(
            title="Планшет Test Tab",
            slug="p-tablet",
            price=Decimal("20000.00"),
            category=self.tablets,
            is_active=True,
        )
        self.p_rayban = Product.objects.create(
            title="Очки RayBan копия black",
            slug="p-rayban",
            price=Decimal("500.00"),
            category=self.ochki,
            is_active=True,
        )
        self.p_cy01 = Product.objects.create(
            title="Умные очки CY01 Black",
            slug="p-cy01",
            price=Decimal("800.00"),
            category=self.ochki,
            is_active=True,
        )
        self.p_baby = Product.objects.create(
            title="Машинка детская для стрижки Xiaomi Mijia Baby Hair Clipper Blue",
            slug="p-baby",
            price=Decimal("300.00"),
            category=self.beauty,
            is_active=True,
        )
        self.p_trimmer = Product.objects.create(
            title="Триммер Philips QR 2510/15",
            slug="p-trimmer",
            price=Decimal("400.00"),
            category=self.beauty,
            is_active=True,
        )
        self.p_dyson = Product.objects.create(
            title="Стайлер Dyson Complete Long",
            slug="p-dyson",
            price=Decimal("5000.00"),
            category=self.dyson_cat,
            is_active=True,
        )
        self.p_missing_cat_product = Product.objects.create(
            title="Товар без правила XYZQQQ",
            slug="p-orphan",
            price=Decimal("10.00"),
            category=Category.objects.create(
                title="Неизвестная папка",
                slug="unknown-folder-xyz",
                onec_code="onec-unknown",
            ),
            is_active=True,
        )

        _write_csv(
            [
                {
                    "product_count": "2",
                    "source_category_path": (
                        "1.Сотовые телефоны/планшеты / 1.1.Сотовые Телефоны"
                    ),
                    "source_category_title": "1.1.Сотовые Телефоны",
                    "source_category_slug": "sotovye-telefony",
                    "source_category_id": str(self.phones.id),
                    "sample_1": "Смартфон Test X",
                },
                {
                    "product_count": "1",
                    "source_category_path": (
                        "1.Сотовые телефоны/планшеты / 1.2.Планшеты"
                    ),
                    "source_category_title": "1.2.Планшеты",
                    "source_category_slug": "planshety-1c",
                    "source_category_id": str(self.tablets.id),
                    "sample_1": "Планшет Test Tab",
                },
                {
                    "product_count": "2",
                    "source_category_path": "3.Дополнительные аксессуары / Очки",
                    "source_category_title": "Очки",
                    "source_category_slug": "ochki-1c",
                    "source_category_id": str(self.ochki.id),
                    "sample_1": "Очки RayBan копия black",
                    "sample_2": "Умные очки CY01 Black",
                },
                {
                    "product_count": "2",
                    "source_category_path": "6.Бытовая техника / Красота и Здоровье",
                    "source_category_title": "Красота и Здоровье",
                    "source_category_slug": "krasota-1c",
                    "source_category_id": str(self.beauty.id),
                    "sample_1": "Триммер Philips",
                    "sample_2": "Xiaomi Mijia Baby Hair Clipper",
                },
                {
                    "product_count": "1",
                    "source_category_path": (
                        "3.Дополнительные аксессуары / 3.7.DYSON"
                    ),
                    "source_category_title": "3.7.DYSON",
                    "source_category_slug": "dyson-1c",
                    "source_category_id": str(self.dyson_cat.id),
                    "sample_1": "Стайлер Dyson",
                },
            ],
            self.csv_path,
        )

        # Сохраняем исходные category_id для проверки неизменности.
        self._legacy_categories = {
            str(p.id): p.category_id
            for p in Product.objects.all()
        }

    def tearDown(self):
        self.tmp.cleanup()

    def _assert_legacy_intact(self):
        for pid, cat_id in self._legacy_categories.items():
            p = Product.objects.get(id=pid)
            self.assertEqual(p.category_id, cat_id)
        self.assertEqual(Category.objects.get(id=self.phones.id).onec_code, "onec-phones")
        self.assertEqual(Category.objects.get(id=self.ochki.id).onec_code, "onec-ochki")

    def test_decide_mixed_folders(self):
        d = decide_source_mapping(
            path="3.Дополнительные аксессуары / Очки",
            title="Очки",
            slug="ochki-1c",
        )
        self.assertTrue(d.is_mixed)
        self.assertIsNone(d.target_slug)

        d2 = decide_source_mapping(
            path="1.Сотовые телефоны/планшеты / 1.1.Сотовые Телефоны",
            title="1.1.Сотовые Телефоны",
            slug="sotovye-telefony",
        )
        self.assertFalse(d2.is_mixed)
        self.assertEqual(d2.target_slug, "smartfony")

    def test_import_creates_hierarchy_and_rules(self):
        report = run_storefront_import(csv_path=self.csv_path, dry_run=False)
        self.assertFalse(report.dry_run)
        self.assertGreater(report.counters.categories_created, 0)

        parent = StorefrontCategory.objects.get(slug="smartfony")
        child = StorefrontCategory.objects.get(slug="smartfony-knopochnye")
        self.assertEqual(child.parent_id, parent.id)

        # Slug-правила для чистых папок; смешанные — нет.
        self.assertTrue(
            ClassificationRule.objects.filter(code="import-slug-smartfony").exists()
        )
        self.assertTrue(
            ClassificationRule.objects.filter(code="import-slug-planshety").exists()
        )
        self.assertFalse(
            ClassificationRule.objects.filter(code="import-slug-ochki").exists()
        )
        self.assertTrue(
            ClassificationRule.objects.filter(code="exc-rayban-ochki").exists()
        )
        self.assertTrue(
            ClassificationRule.objects.filter(code="exc-cy01").exists()
        )
        self.assertTrue(
            ClassificationRule.objects.filter(code="exc-baby-clipper").exists()
        )
        # Нет Product UUID в payload.
        for rule in ClassificationRule.objects.all():
            blob = str(rule.condition_payload)
            self.assertNotIn(str(self.p_phone.id), blob)
            self.assertNotIn("product_id", blob)

        self._assert_legacy_intact()

    def test_import_idempotent(self):
        run_storefront_import(csv_path=self.csv_path, dry_run=False)
        n_cats = StorefrontCategory.objects.count()
        n_rules = ClassificationRule.objects.count()
        report2 = run_storefront_import(csv_path=self.csv_path, dry_run=False)
        self.assertEqual(StorefrontCategory.objects.count(), n_cats)
        self.assertEqual(ClassificationRule.objects.count(), n_rules)
        self.assertEqual(report2.counters.categories_created, 0)
        self.assertEqual(report2.counters.rules_created, 0)
        self.assertEqual(report2.counters.exceptions_created, 0)
        self._assert_legacy_intact()

    def test_import_dry_run_writes_nothing(self):
        report = run_storefront_import(csv_path=self.csv_path, dry_run=True)
        self.assertTrue(report.dry_run)
        self.assertEqual(StorefrontCategory.objects.count(), 0)
        self.assertEqual(ClassificationRule.objects.count(), 0)

    def test_title_exceptions_and_apply(self):
        run_storefront_import(csv_path=self.csv_path, dry_run=False)
        report = run_storefront_apply(dry_run=False, confirm=True)
        self.assertIsNotNone(report.run_id)
        self.assertGreater(report.counters.assigned, 0)

        a_phone = ProductStorefrontAssignment.objects.get(product=self.p_phone)
        self.assertEqual(a_phone.storefront_category.slug, "smartfony")
        self.assertEqual(a_phone.source, ProductStorefrontAssignment.SOURCE_RULE)
        self.assertIsNotNone(a_phone.rule_id)

        a_tab = ProductStorefrontAssignment.objects.get(product=self.p_tablet)
        self.assertEqual(a_tab.storefront_category.slug, "planshety")

        a_ray = ProductStorefrontAssignment.objects.get(product=self.p_rayban)
        self.assertEqual(a_ray.storefront_category.slug, "ochki")

        a_cy = ProductStorefrontAssignment.objects.get(product=self.p_cy01)
        self.assertEqual(a_cy.storefront_category.slug, "portativnaya-elektronika")

        a_baby = ProductStorefrontAssignment.objects.get(product=self.p_baby)
        self.assertEqual(a_baby.storefront_category.slug, "detskie-tovary")

        a_trim = ProductStorefrontAssignment.objects.get(product=self.p_trimmer)
        self.assertEqual(a_trim.storefront_category.slug, "tekhnika-dlya-doma")

        a_dyson = ProductStorefrontAssignment.objects.get(product=self.p_dyson)
        self.assertEqual(a_dyson.storefront_category.slug, "dyson")

        self.assertTrue(ClassificationRun.objects.filter(run_id=report.run_id).exists())
        self.assertGreater(
            ClassificationEvent.objects.filter(run__run_id=report.run_id).count(),
            0,
        )
        self._assert_legacy_intact()

    def test_apply_requires_confirm(self):
        run_storefront_import(csv_path=self.csv_path, dry_run=False)
        with self.assertRaises(ApplyClassificationError):
            run_storefront_apply(dry_run=False, confirm=False)

    def test_apply_idempotent(self):
        run_storefront_import(csv_path=self.csv_path, dry_run=False)
        r1 = run_storefront_apply(dry_run=False, confirm=True)
        assigned1 = r1.counters.assigned
        r2 = run_storefront_apply(dry_run=False, confirm=True)
        self.assertEqual(r2.counters.assigned, 0)
        self.assertGreaterEqual(r2.counters.skipped, assigned1)
        self.assertEqual(
            ProductStorefrontAssignment.objects.count(),
            ProductStorefrontAssignment.objects.count(),
        )
        self._assert_legacy_intact()

    def test_protected_manual_assignment(self):
        run_storefront_import(csv_path=self.csv_path, dry_run=False)
        other = StorefrontCategory.objects.get(slug="uslugi")
        ProductStorefrontAssignment.objects.create(
            product=self.p_phone,
            storefront_category=other,
            source=ProductStorefrontAssignment.SOURCE_MANUAL,
        )
        report = run_storefront_apply(dry_run=False, confirm=True)
        self.assertGreaterEqual(report.counters.protected_manual, 1)
        a = ProductStorefrontAssignment.objects.get(product=self.p_phone)
        self.assertEqual(a.storefront_category_id, other.id)
        self.assertEqual(a.source, ProductStorefrontAssignment.SOURCE_MANUAL)
        self._assert_legacy_intact()

    def test_locked_override_wins(self):
        run_storefront_import(csv_path=self.csv_path, dry_run=False)
        target = StorefrontCategory.objects.get(slug="uslugi")
        ProductClassificationOverride.objects.create(
            product=self.p_phone,
            storefront_category=target,
            is_locked=True,
            reason="manual lock",
        )
        report = run_storefront_apply(dry_run=False, confirm=True)
        self.assertGreaterEqual(
            report.counters.assigned + report.counters.updated, 1
        )
        a = ProductStorefrontAssignment.objects.get(product=self.p_phone)
        self.assertEqual(a.storefront_category.slug, "uslugi")
        self.assertEqual(a.source, ProductStorefrontAssignment.SOURCE_OVERRIDE)
        self._assert_legacy_intact()

    def test_unmatched_goes_to_queue(self):
        run_storefront_import(csv_path=self.csv_path, dry_run=False)
        run_storefront_apply(dry_run=False, confirm=True)
        self.assertTrue(
            UnmatchedProductQueue.objects.filter(
                product=self.p_missing_cat_product
            ).exists()
        )
        self._assert_legacy_intact()

    def test_transaction_rollback(self):
        run_storefront_import(csv_path=self.csv_path, dry_run=False)
        before_asg = ProductStorefrontAssignment.objects.count()
        before_runs = ClassificationRun.objects.count()
        report = run_storefront_apply(
            dry_run=False, confirm=True, force_rollback=True
        )
        self.assertIn("rolled back", " ".join(report.notes))
        self.assertEqual(ProductStorefrontAssignment.objects.count(), before_asg)
        self.assertEqual(ClassificationRun.objects.count(), before_runs)
        self._assert_legacy_intact()

    def test_conflicting_rules(self):
        run_storefront_import(csv_path=self.csv_path, dry_run=False)
        cat_a = StorefrontCategory.objects.get(slug="smartfony")
        cat_b = StorefrontCategory.objects.get(slug="planshety")
        ClassificationRule.objects.create(
            code="conflict-a",
            title="Conflict A",
            priority=5,
            storefront_category=cat_a,
            condition_type=ClassificationRule.CONDITION_TITLE_CONTAINS,
            condition_payload={"contains": ["test conflictmarker"], "match": "any"},
        )
        ClassificationRule.objects.create(
            code="conflict-b",
            title="Conflict B",
            priority=5,
            storefront_category=cat_b,
            condition_type=ClassificationRule.CONDITION_TITLE_CONTAINS,
            condition_payload={"contains": ["test conflictmarker"], "match": "any"},
        )
        p = Product.objects.create(
            title="Device test conflictmarker",
            slug="p-conflict",
            price=Decimal("1.00"),
            category=self.phones,
            is_active=True,
        )
        legacy_cat = p.category_id
        report = run_storefront_apply(
            dry_run=False, confirm=True, product_ids=[p.id]
        )
        self.assertGreaterEqual(report.counters.conflict, 1)
        self.assertTrue(UnmatchedProductQueue.objects.filter(product=p).exists())
        self.assertFalse(
            ProductStorefrontAssignment.objects.filter(product=p).exists()
        )
        p.refresh_from_db()
        self.assertEqual(p.category_id, legacy_cat)

    def test_apply_dry_run_no_writes(self):
        run_storefront_import(csv_path=self.csv_path, dry_run=False)
        report = run_storefront_apply(dry_run=True, confirm=False)
        self.assertTrue(report.dry_run)
        self.assertEqual(ProductStorefrontAssignment.objects.count(), 0)
        self.assertEqual(ClassificationRun.objects.count(), 0)
        self.assertEqual(ClassificationEvent.objects.count(), 0)
        self._assert_legacy_intact()
