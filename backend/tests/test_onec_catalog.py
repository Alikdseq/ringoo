"""Тесты парсера и dry-run импорта 1С (без HTTP к 1С)."""

from __future__ import annotations

import tempfile
import uuid
from pathlib import Path

from django.test import TestCase

from apps.products.models import Category, Product
from integrations.onec.client import OneCClient, OneCClientError
from integrations.onec.importer import (
    ImportMode,
    plan_catalog_import,
    plan_catalog_import_from_xml_strings,
    write_import_report,
)
from integrations.onec.parser import (
    OneCParseError,
    _root_from_source,
    parse_catalog_files,
    parse_folders_xml,
    parse_products_xml,
)

FIXTURES = Path(__file__).resolve().parents[1] / "integrations" / "onec" / "fixtures"
FOLDERS = FIXTURES / "sample_folders.xml"
PRODUCTS = FIXTURES / "sample_products.xml"

_MINI_FOLDERS_XML = (
    '<?xml version="1.0"?>'
    "<ПапкиНоменклатуры>"
    '<Папка code="F1" parentCode="" name="Phones"/>'
    "</ПапкиНоменклатуры>"
)


class RootFromSourceTests(TestCase):
    """_root_from_source: XML string/bytes vs filesystem path (no Errno 36)."""

    def test_xml_string(self):
        root = _root_from_source(_MINI_FOLDERS_XML)
        self.assertTrue(root.tag.endswith("ПапкиНоменклатуры") or "Папки" in root.tag)

    def test_xml_bytes(self):
        root = _root_from_source(_MINI_FOLDERS_XML.encode("utf-8"))
        self.assertIsNotNone(root)

    def test_xml_path_object(self):
        root = _root_from_source(FOLDERS)
        self.assertIsNotNone(root)

    def test_xml_string_path_to_existing_file(self):
        root = _root_from_source(str(FOLDERS))
        self.assertIsNotNone(root)

    def test_empty_string(self):
        with self.assertRaises(OneCParseError) as ctx:
            _root_from_source("   ")
        self.assertIn("Пустой", str(ctx.exception))

    def test_empty_bytes(self):
        with self.assertRaises(OneCParseError) as ctx:
            _root_from_source(b"  \n")
        self.assertIn("Пустой", str(ctx.exception))

    def test_invalid_xml_string(self):
        with self.assertRaises(OneCParseError) as ctx:
            _root_from_source("<root><unclosed>")
        self.assertIn("Невалидный", str(ctx.exception))

    def test_bom_and_leading_whitespace(self):
        payload = "\ufeff  \n\t" + _MINI_FOLDERS_XML
        root = _root_from_source(payload)
        self.assertIsNotNone(root)

    def test_large_xml_string_not_treated_as_filename(self):
        # Longer than typical NAME_MAX (255); previously Path(source).is_file()
        # raised OSError Errno 36 on Linux.
        padding = "x" * 4000
        huge = (
            '<?xml version="1.0"?>'
            f'<ПапкиНоменклатуры><!--{padding}-->'
            '<Папка code="F1" parentCode="" name="Phones"/>'
            "</ПапкиНоменклатуры>"
        )
        self.assertGreater(len(huge), 255)
        root = _root_from_source(huge)
        self.assertIsNotNone(root)

    def test_xxe_rejected(self):
        evil = (
            '<?xml version="1.0"?>'
            '<!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>'
            "<ПапкиНоменклатуры><Папка code='1' parentCode='' name='&xxe;'/></ПапкиНоменклатуры>"
        )
        with self.assertRaises(OneCParseError) as ctx:
            _root_from_source(evil)
        msg = str(ctx.exception).lower()
        self.assertTrue(
            "небезопас" in msg or "forbidden" in msg or "entity" in msg or " entit" in msg,
            msg,
        )

    def test_missing_file_path_string(self):
        with self.assertRaises(OneCParseError) as ctx:
            _root_from_source("/tmp/ringoo_missing_onec_catalog_xyz.xml")
        self.assertIn("не найден", str(ctx.exception).lower())


class OneCParserTests(TestCase):
    def test_parse_folders(self):
        folders = parse_folders_xml(FOLDERS)
        self.assertGreaterEqual(len(folders), 1)
        self.assertIn("00-00000002", {f.code for f in folders})

    def test_parse_products_empty_quantity_is_none(self):
        rows = parse_products_xml(PRODUCTS)
        empty = [r for r in rows if not r.has_warehouse]
        self.assertTrue(empty)
        for r in empty:
            self.assertIsNone(r.parse_quantity())

    def test_parse_catalog_files(self):
        parsed = parse_catalog_files(FOLDERS, PRODUCTS)
        self.assertTrue(parsed.folders)
        self.assertTrue(parsed.product_rows)

    def test_parse_folders_from_xml_string(self):
        folders = parse_folders_xml(_MINI_FOLDERS_XML)
        self.assertEqual(len(folders), 1)
        self.assertEqual(folders[0].code, "F1")


class OneCDryRunTests(TestCase):
    def test_dry_run_does_not_write_db(self):
        before_c = Category.objects.count()
        before_p = Product.objects.count()
        plan = plan_catalog_import(FOLDERS, PRODUCTS, mode=ImportMode.DRY_RUN)
        self.assertEqual(plan.mode, "dry_run")
        self.assertGreater(plan.folder_count, 0)
        self.assertGreater(plan.unique_product_count, 0)
        self.assertEqual(Category.objects.count(), before_c)
        self.assertEqual(Product.objects.count(), before_p)

    def test_orphan_category_flagged(self):
        plan = plan_catalog_import(FOLDERS, PRODUCTS, mode=ImportMode.DRY_RUN)
        self.assertIn("product_missing_category", {i["type"] for i in plan.issues})

    def test_duplicate_codes_one_product_action(self):
        plan = plan_catalog_import(FOLDERS, PRODUCTS, mode=ImportMode.DRY_RUN)
        codes = [p.onec_code for p in plan.products]
        self.assertEqual(len(codes), len(set(codes)))

    def test_report_written(self):
        plan = plan_catalog_import(FOLDERS, PRODUCTS, mode=ImportMode.DRY_RUN)
        with tempfile.TemporaryDirectory() as tmp:
            out = write_import_report(plan, Path(tmp) / "report.json")
            self.assertTrue(out.is_file())
            self.assertIn("unique_product_count", out.read_text(encoding="utf-8"))


class OneCClientTests(TestCase):
    def test_disabled_by_default(self):
        client = OneCClient(enabled=False, base_url="http://localhost/razrab/hs")
        with self.assertRaises(OneCClientError):
            client.fetch_folders_xml()

    def test_build_url(self):
        client = OneCClient(enabled=False, base_url="http://localhost/razrab/hs")
        self.assertTrue(client.build_url("CatalogFolders/folders").endswith("CatalogFolders/folders"))


class OneCMatchExistingTests(TestCase):
    def test_match_existing_by_onec_code(self):
        # Родитель APPLE в выгрузке сам ссылается на код вне файла.
        # Без этого якоря цепочка получает skip и товар не обновляется.
        Category.objects.create(
            title="Якорь выгрузки",
            slug="onec-anchor-999",
            onec_code="99999997449",
            is_active=True,
        )
        root = Category.objects.create(
            title="IPhone 17",
            slug="iphone-17-onec-test",
            onec_code="00-00035237",
            is_active=True,
        )
        Product.objects.create(
            title="Existing iPhone",
            slug="existing-onec-iphone-17",
            sku="OLD-SKU",
            onec_code="00-00000126",
            category=root,
            price="100.00",
            is_active=True,
        )
        plan = plan_catalog_import(FOLDERS, PRODUCTS, mode=ImportMode.DRY_RUN)
        hit = next(p for p in plan.products if p.onec_code == "00-00000126")
        self.assertEqual(hit.action, "update")
        self.assertEqual(hit.matched_by, "onec_code")
        self.assertEqual(hit.site_slug, "existing-onec-iphone-17")


def _folders_xml(rows: list[tuple[str, str, str]]) -> str:
    body = "".join(
        f'<Папка code="{code}" parentCode="{parent}" name="{name}"/>' for code, parent, name in rows
    )
    return f'<?xml version="1.0"?><ПапкиНоменклатуры>{body}</ПапкиНоменклатуры>'


def _products_xml(rows: list[tuple[str, str, str]]) -> str:
    from tests.onec_test_utils import TEST_RETAIL_WH_ID, TEST_RETAIL_WH_NAME

    body = "".join(
        (
            f'<Товар code="{code}" parentCode="{parent}" name="{name}" '
            f'type="" typeID="" sklad="{TEST_RETAIL_WH_NAME}" skladID="{TEST_RETAIL_WH_ID}" '
            f'series="" seriesID="" quantity="1" price="100.00"/>'
        )
        for code, parent, name in rows
    )
    return f'<?xml version="1.0"?><Товары>{body}</Товары>'


class OneCHomonymCategoryTests(TestCase):
    """Одноимённые папки 1С в разных родителях — разные категории."""

    def setUp(self):
        self.android = Category.objects.create(title="Андроиды", slug="androidy", onec_code="ANDR")
        self.tablets = Category.objects.create(title="Планшеты", slug="planshety", onec_code="PLAN")
        self.samsung = Category.objects.create(title="Samsung", slug="samsung", onec_code="SAM")
        self.chargers = Category.objects.create(title="Зарядки", slug="zaryadki", onec_code="CHG")
        self.wireless = Category.objects.create(title="Беспроводные", slug="besprovodnye", onec_code="RAD")
        self.speakers = Category.objects.create(title="Динамики", slug="dinamiki", onec_code="SPK")
        self.old = {
            "infinix": Category.objects.create(
                title="Infinix", slug="infinix", onec_code="INF-OLD", parent=self.android
            ),
            "breaking": Category.objects.create(
                title="Breaking", slug="breaking", onec_code="BR-OLD", parent=self.samsung
            ),
            "tecno": Category.objects.create(
                title="Tecno", slug="tecno", onec_code="TEC-OLD", parent=self.android
            ),
            "jbl": Category.objects.create(
                title="JBL", slug="jbl", onec_code="JBL-OLD", parent=self.speakers
            ),
        }

    def _plan(self):
        folders = _folders_xml(
            [
                ("ANDR", "", "Андроиды"),
                ("PLAN", "", "Планшеты"),
                ("SAM", "", "Samsung"),
                ("CHG", "", "Зарядки"),
                ("RAD", "", "Беспроводные"),
                ("SPK", "", "Динамики"),
                ("INF-OLD", "ANDR", "Infinix"),
                ("INF-NEW", "PLAN", "Infinix"),
                ("BR-OLD", "SAM", "Breaking"),
                ("BR-NEW", "CHG", "Breaking"),
                ("TEC-OLD", "ANDR", "Tecno"),
                ("TEC-NEW", "RAD", "Tecno"),
                ("JBL-OLD", "SPK", "JBL"),
                ("JBL-NEW", "RAD", "JBL"),
            ]
        )
        products = _products_xml(
            [
                ("P-INF", "INF-NEW", "Infinix Tab"),
                ("P-BR", "BR-NEW", "Breaking Cable"),
                ("P-TEC", "TEC-NEW", "Tecno Buds"),
                ("P-JBL", "JBL-NEW", "JBL Buds"),
            ]
        )
        return plan_catalog_import_from_xml_strings(folders, products, mode=ImportMode.DRY_RUN)

    def test_homonyms_are_separate_and_old_slugs_stay(self):
        plan = self._plan()
        by_code = {row.onec_code: row for row in plan.categories}
        self.assertEqual(by_code["INF-OLD"].action, "update")
        self.assertEqual(by_code["INF-OLD"].site_slug, "infinix")
        self.assertEqual(by_code["INF-OLD"].site_id, str(self.old["infinix"].id))
        self.assertEqual(by_code["INF-NEW"].action, "create")
        self.assertEqual(by_code["INF-NEW"].site_slug, "planshety-infinix")
        self.assertEqual(by_code["BR-OLD"].site_slug, "breaking")
        self.assertEqual(by_code["BR-NEW"].action, "create")
        self.assertEqual(by_code["BR-NEW"].site_slug, "zaryadki-breaking")
        self.assertEqual(by_code["TEC-OLD"].site_slug, "tecno")
        self.assertEqual(by_code["TEC-NEW"].site_slug, "besprovodnye-tecno")
        self.assertEqual(by_code["JBL-OLD"].site_slug, "jbl")
        self.assertEqual(by_code["JBL-NEW"].site_slug, "besprovodnye-jbl")
        self.assertEqual(uuid.UUID(by_code["INF-OLD"].site_id), self.old["infinix"].id)

        new_product = next(row for row in plan.products if row.onec_code == "P-INF")
        self.assertEqual(new_product.action, "create")
        self.assertEqual(new_product.parent_code, "INF-NEW")

    def test_apply_and_repeat_import_does_not_duplicate(self):
        from tests.onec_plan_apply_helpers import persist_and_apply_for_tests
        from tests.onec_test_utils import ensure_confirmed_stores

        ensure_confirmed_stores()
        plan = self._plan()
        self.assertTrue(plan.apply_allowed, plan.apply_blockers)
        persist_and_apply_for_tests(plan)

        created = Category.objects.get(onec_code="INF-NEW")
        self.assertEqual(created.slug, "planshety-infinix")
        self.assertEqual(created.parent_id, self.tablets.id)
        self.assertEqual(created.title, "Infinix")
        self.old["infinix"].refresh_from_db()
        self.assertEqual(self.old["infinix"].slug, "infinix")
        self.assertEqual(self.old["infinix"].parent_id, self.android.id)
        self.assertEqual(self.old["infinix"].onec_code, "INF-OLD")
        self.assertEqual(Category.objects.filter(title="Infinix").count(), 2)
        product = Product.objects.get(onec_code="P-INF")
        self.assertEqual(product.category_id, created.id)

        again = self._plan()
        again_new = next(row for row in again.categories if row.onec_code == "INF-NEW")
        self.assertEqual(again_new.action, "update")
        self.assertEqual(again_new.site_slug, "planshety-infinix")
        persist_and_apply_for_tests(again)
        self.assertEqual(Category.objects.filter(onec_code="INF-NEW").count(), 1)
        self.assertEqual(Category.objects.filter(title="Infinix").count(), 2)
        created.refresh_from_db()
        self.assertEqual(created.slug, "planshety-infinix")

    def test_empty_onec_matches_only_same_parent(self):
        blank = Category.objects.create(
            title="Infinix",
            slug="custom-infinix",
            onec_code=None,
            parent=self.android,
        )
        folders = _folders_xml(
            [
                ("ANDR", "", "Андроиды"),
                ("PLAN", "", "Планшеты"),
                ("INF-BIND", "ANDR", "Infinix"),
                ("INF-OTHER", "PLAN", "Infinix"),
            ]
        )
        products = _products_xml([("P1", "INF-OTHER", "Other")])
        plan = plan_catalog_import_from_xml_strings(folders, products, mode=ImportMode.DRY_RUN)
        by_code = {row.onec_code: row for row in plan.categories}
        self.assertEqual(by_code["INF-BIND"].action, "update")
        self.assertEqual(by_code["INF-BIND"].site_id, str(blank.id))
        self.assertEqual(by_code["INF-BIND"].site_slug, "custom-infinix")
        self.assertEqual(by_code["INF-OTHER"].action, "create")
        self.assertEqual(by_code["INF-OTHER"].site_slug, "planshety-infinix")
        self.assertNotEqual(by_code["INF-OTHER"].site_id, str(blank.id))

    def test_does_not_overwrite_foreign_onec_code(self):
        taken = Category.objects.create(
            title="Infinix",
            slug="planshety-infinix",
            onec_code="INF-TAKEN",
            parent=self.tablets,
        )
        folders = _folders_xml(
            [
                ("PLAN", "", "Планшеты"),
                ("INF-NEW", "PLAN", "Infinix"),
            ]
        )
        products = _products_xml([("P1", "INF-NEW", "Tab")])
        plan = plan_catalog_import_from_xml_strings(folders, products, mode=ImportMode.DRY_RUN)
        action = next(row for row in plan.categories if row.onec_code == "INF-NEW")
        self.assertEqual(action.action, "create")
        self.assertEqual(action.site_slug, "planshety-infinix-2")
        self.assertNotEqual(action.site_id, str(taken.id))
        taken.refresh_from_db()
        self.assertEqual(taken.onec_code, "INF-TAKEN")
        self.assertEqual(taken.slug, "planshety-infinix")

    def test_missing_parent_is_not_created_at_root(self):
        from tests.onec_plan_apply_helpers import persist_and_apply_for_tests
        from tests.onec_test_utils import ensure_confirmed_stores

        ensure_confirmed_stores()
        folders = _folders_xml(
            [
                ("OK", "", "Нормальная"),
                ("ORPH", "NOPE", "Сирота"),
            ]
        )
        products = _products_xml(
            [
                ("P-OK", "OK", "Ok item"),
                ("P-ORPH", "ORPH", "Lost item"),
            ]
        )
        plan = plan_catalog_import_from_xml_strings(folders, products, mode=ImportMode.DRY_RUN)
        by_code = {row.onec_code: row for row in plan.categories}
        self.assertEqual(by_code["ORPH"].action, "skip")
        self.assertEqual(by_code["OK"].action, "create")
        self.assertIn("folder_missing_parent", {row["type"] for row in plan.issues})
        lost = next(row for row in plan.products if row.onec_code == "P-ORPH")
        self.assertEqual(lost.action, "skip")
        self.assertIn(
            "parent_skipped",
            {row.get("reason") for row in plan.issues if row.get("onec_code") == "P-ORPH"},
        )
        self.assertTrue(plan.apply_allowed, plan.apply_blockers)
        persist_and_apply_for_tests(plan)
        self.assertFalse(Category.objects.filter(title="Сирота").exists())
        self.assertFalse(Product.objects.filter(onec_code="P-ORPH").exists())
        ok = Category.objects.get(onec_code="OK")
        self.assertIsNone(ok.parent_id)
        self.assertTrue(Product.objects.filter(onec_code="P-OK", category=ok).exists())

    def test_skipped_parent_blocks_child_and_product(self):
        folders = _folders_xml(
            [
                ("MID", "NOPE", "Середина"),
                ("LEAF", "MID", "Лист"),
            ]
        )
        products = _products_xml([("P-LEAF", "LEAF", "Leaf item")])
        plan = plan_catalog_import_from_xml_strings(folders, products, mode=ImportMode.DRY_RUN)
        by_code = {row.onec_code: row for row in plan.categories}
        self.assertEqual(by_code["MID"].action, "skip")
        self.assertEqual(by_code["LEAF"].action, "skip")
        self.assertIn("folder_parent_skipped", {row["type"] for row in plan.issues})
        leaf = next(row for row in plan.products if row.onec_code == "P-LEAF")
        self.assertEqual(leaf.action, "skip")
        self.assertIn(
            "parent_skipped",
            {row.get("reason") for row in plan.issues if row.get("onec_code") == "P-LEAF"},
        )

    def test_apply_error_rolls_back_categories(self):
        from unittest.mock import patch

        from tests.onec_plan_apply_helpers import persist_and_apply_for_tests
        from tests.onec_test_utils import ensure_confirmed_stores

        ensure_confirmed_stores()
        before = Category.objects.count()
        folders = _folders_xml(
            [
                ("A1", "", "Первая"),
                ("B1", "", "Вторая"),
            ]
        )
        products = _products_xml([("P1", "A1", "Item")])
        plan = plan_catalog_import_from_xml_strings(folders, products, mode=ImportMode.DRY_RUN)
        self.assertTrue(plan.apply_allowed, plan.apply_blockers)
        real_create = Category.objects.create
        calls = {"n": 0}

        def explode(*args, **kwargs):
            calls["n"] += 1
            if calls["n"] >= 2:
                raise RuntimeError("forced apply failure")
            return real_create(*args, **kwargs)

        with patch("integrations.onec.importer.Category.objects.create", side_effect=explode):
            with self.assertRaises(RuntimeError):
                persist_and_apply_for_tests(plan)
        self.assertEqual(Category.objects.count(), before)
        self.assertFalse(Product.objects.filter(onec_code="P1").exists())


class OneCHierarchyGuardTests(TestCase):
    """Битый родитель не создаёт и не переносит категории и товары."""

    def test_missing_parent_child_and_grandchild_are_skip(self):
        folders = _folders_xml(
            [
                ("MID", "NOPE", "Середина"),
                ("LEAF", "MID", "Лист"),
                ("GRAND", "LEAF", "Внук"),
            ]
        )
        products = _products_xml([("P-NEW", "GRAND", "Новый товар")])
        plan = plan_catalog_import_from_xml_strings(folders, products, mode=ImportMode.DRY_RUN)
        by_code = {row.onec_code: row for row in plan.categories}
        self.assertEqual(by_code["MID"].action, "skip")
        self.assertEqual(by_code["LEAF"].action, "skip")
        self.assertEqual(by_code["GRAND"].action, "skip")
        self.assertIn("folder_missing_parent", {row["type"] for row in plan.issues})
        self.assertGreaterEqual(
            sum(1 for row in plan.issues if row["type"] == "folder_parent_skipped"),
            2,
        )
        product = next(row for row in plan.products if row.onec_code == "P-NEW")
        self.assertEqual(product.action, "skip")

    def test_existing_category_with_missing_parent_is_not_updated(self):
        from tests.onec_plan_apply_helpers import persist_and_apply_for_tests
        from tests.onec_test_utils import ensure_confirmed_stores

        ensure_confirmed_stores()
        parent = Category.objects.create(title="Андроиды", slug="androidy-guard", onec_code="ANDR")
        kept = Category.objects.create(
            title="Старое имя",
            slug="kept-slug",
            onec_code="KEEP",
            parent=parent,
        )
        folders = _folders_xml(
            [
                ("KEEP", "MISSING", "Новое имя"),
                ("CHILD", "KEEP", "Потомок"),
                ("OK", "", "Нормальная"),
            ]
        )
        products = _products_xml([("P-OK", "OK", "Ok")])
        plan = plan_catalog_import_from_xml_strings(folders, products, mode=ImportMode.DRY_RUN)
        by_code = {row.onec_code: row for row in plan.categories}
        self.assertEqual(by_code["KEEP"].action, "skip")
        self.assertEqual(by_code["KEEP"].site_slug, "kept-slug")
        self.assertEqual(by_code["CHILD"].action, "skip")
        self.assertTrue(plan.apply_allowed, plan.apply_blockers)
        persist_and_apply_for_tests(plan)
        kept.refresh_from_db()
        self.assertEqual(kept.title, "Старое имя")
        self.assertEqual(kept.slug, "kept-slug")
        self.assertEqual(kept.onec_code, "KEEP")
        self.assertEqual(kept.parent_id, parent.id)
        self.assertFalse(Category.objects.filter(onec_code="CHILD").exists())

    def test_existing_product_is_not_moved_when_category_skipped(self):
        from tests.onec_plan_apply_helpers import persist_and_apply_for_tests
        from tests.onec_test_utils import ensure_confirmed_stores

        ensure_confirmed_stores()
        parent = Category.objects.create(title="Андроиды", slug="androidy-prod", onec_code="ANDR")
        kept = Category.objects.create(title="Infinix", slug="infinix-kept", onec_code="INF", parent=parent)
        product = Product.objects.create(
            title="Старый телефон",
            slug="old-phone",
            sku="OLD-PHONE",
            onec_code="P-OLD",
            category=kept,
            price="10.00",
            is_active=True,
        )
        folders = _folders_xml(
            [
                ("INF", "MISSING", "Infinix"),
                ("OK", "", "Нормальная"),
            ]
        )
        products = _products_xml(
            [
                ("P-OLD", "INF", "Новое имя"),
                ("P-OK", "OK", "Другой"),
            ]
        )
        plan = plan_catalog_import_from_xml_strings(folders, products, mode=ImportMode.DRY_RUN)
        old_action = next(row for row in plan.products if row.onec_code == "P-OLD")
        self.assertEqual(old_action.action, "skip")
        self.assertTrue(plan.apply_allowed, plan.apply_blockers)
        persist_and_apply_for_tests(plan)
        product.refresh_from_db()
        self.assertEqual(product.title, "Старый телефон")
        self.assertEqual(product.slug, "old-phone")
        self.assertEqual(product.category_id, kept.id)
        self.assertEqual(product.price, 10)
        kept.refresh_from_db()
        self.assertEqual(kept.slug, "infinix-kept")
        self.assertEqual(kept.parent_id, parent.id)

    def test_apply_raises_when_category_parent_missing(self):
        from tests.onec_plan_apply_helpers import persist_and_apply_for_tests
        from tests.onec_test_utils import ensure_confirmed_stores

        ensure_confirmed_stores()
        folders = _folders_xml([("OK", "", "Нормальная")])
        products = _products_xml([("P1", "OK", "Item")])
        plan = plan_catalog_import_from_xml_strings(folders, products, mode=ImportMode.DRY_RUN)
        next(row for row in plan.categories if row.onec_code == "OK").parent_code = "GONE"
        before = Category.objects.count()
        with self.assertRaises(ValueError):
            persist_and_apply_for_tests(plan)
        self.assertEqual(Category.objects.count(), before)
        self.assertFalse(Product.objects.filter(onec_code="P1").exists())

    def test_apply_raises_when_product_category_missing(self):
        from tests.onec_plan_apply_helpers import persist_and_apply_for_tests
        from tests.onec_test_utils import ensure_confirmed_stores

        ensure_confirmed_stores()
        folders = _folders_xml([("OK", "", "Нормальная")])
        products = _products_xml([("P1", "OK", "Item")])
        plan = plan_catalog_import_from_xml_strings(folders, products, mode=ImportMode.DRY_RUN)
        next(row for row in plan.products if row.onec_code == "P1").parent_code = "GONE"
        before = Category.objects.count()
        with self.assertRaises(ValueError):
            persist_and_apply_for_tests(plan)
        self.assertEqual(Category.objects.count(), before)
        self.assertFalse(Product.objects.filter(onec_code="P1").exists())

    def test_apply_stock_failure_rolls_back_catalog_and_stock(self):
        from unittest.mock import patch

        from apps.stores.models import Stock
        from apps.stores.stock_ops import apply_onec_stock_upserts_batch
        from tests.onec_plan_apply_helpers import persist_and_apply_for_tests
        from tests.onec_test_utils import TEST_RETAIL_WH_ID, ensure_confirmed_stores

        stores = ensure_confirmed_stores()
        old_cat = Category.objects.create(title="Старая", slug="old-cat-stock", onec_code="OLD-CAT")
        old_product = Product.objects.create(
            title="Старый",
            slug="old-stock-product",
            sku="OLD-STOCK",
            onec_code="P-STOCK-OLD",
            category=old_cat,
            price="5.00",
            is_active=True,
        )
        stock = Stock.objects.create(
            product=old_product,
            store=stores[TEST_RETAIL_WH_ID],
            quantity=7,
            reserved_quantity=0,
        )
        folders = _folders_xml([("NEW", "", "Новая")])
        products = _products_xml([("P-NEW", "NEW", "Новый")])
        plan = plan_catalog_import_from_xml_strings(folders, products, mode=ImportMode.DRY_RUN)
        self.assertTrue(plan.apply_allowed, plan.apply_blockers)

        def boom(*args, **kwargs):
            apply_onec_stock_upserts_batch(*args, **kwargs)
            raise RuntimeError("stock failed")

        with patch("apps.stores.stock_ops.apply_onec_stock_upserts_batch", side_effect=boom):
            with self.assertRaises(RuntimeError):
                persist_and_apply_for_tests(plan)
        self.assertFalse(Category.objects.filter(onec_code="NEW").exists())
        self.assertFalse(Product.objects.filter(onec_code="P-NEW").exists())
        stock.refresh_from_db()
        self.assertEqual(stock.quantity, 7)

    def test_cyrillic_parent_slug_is_stable(self):
        folders = _folders_xml(
            [
                ("CHG", "", "Зарядки/адаптеры"),
                ("BR", "CHG", "Breaking"),
                ("RAD", "", "Беспроводные"),
                ("JBL", "RAD", "JBL"),
            ]
        )
        products = _products_xml([("P1", "BR", "Cable")])
        plan = plan_catalog_import_from_xml_strings(folders, products, mode=ImportMode.DRY_RUN)
        by_code = {row.onec_code: row for row in plan.categories}
        self.assertEqual(by_code["CHG"].site_slug, "zaryadki-adaptery")
        self.assertEqual(by_code["BR"].site_slug, "zaryadki-adaptery-breaking")
        self.assertEqual(by_code["JBL"].site_slug, "besprovodnye-jbl")

    def test_skip_reasons_stay_warnings(self):
        from integrations.onec.reporting import classify_issue

        self.assertEqual(classify_issue({"type": "folder_missing_parent"}), "warning")
        self.assertEqual(classify_issue({"type": "folder_parent_skipped"}), "warning")
        self.assertEqual(classify_issue({"type": "category_slug_conflict"}), "warning")
        self.assertNotEqual(classify_issue({"type": "folder_missing_parent"}), "info")
