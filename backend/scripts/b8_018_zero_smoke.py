#!/usr/bin/env python
from __future__ import annotations

import os
import sys
from decimal import Decimal
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_ROOT))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.test")

import django

django.setup()

from django.db import transaction
from django.test.runner import DiscoverRunner
from django.test.utils import setup_test_environment


def main() -> int:
    setup_test_environment()
    runner = DiscoverRunner(verbosity=0, interactive=False, keepdb=False)
    old = runner.setup_databases()
    try:
        from apps.products.models import Category, Product
        from apps.stores.models import Stock
        from integrations.onec.importer import (
            ImportMode,
            apply_catalog_import,
            plan_catalog_import_from_xml_strings,
        )
        from tests.onec_test_utils import (
            TEST_RETAIL_WH_ID,
            TEST_RETAIL_WH_NAME,
            ensure_confirmed_stores,
        )

        stores = ensure_confirmed_stores()
        cat = Category.objects.create(
            title="Z", slug="z-b8018", onec_code="SYN-CAT-001", is_active=True
        )
        p = Product.objects.create(
            title="P",
            slug="p-b8018",
            price=Decimal("1"),
            category=cat,
            onec_code="SYN-000000",
            is_active=True,
        )
        store = stores[TEST_RETAIL_WH_ID]
        Stock.objects.create(
            product=p,
            store=store,
            onec_series_id="OLD",
            quantity=5,
            reserved_quantity=1,
        )
        folders = (
            '<?xml version="1.0"?><ПапкиНоменклатуры>'
            '<Папка code="SYN-CAT-001" parentCode="" name="Z"/>'
            "</ПапкиНоменклатуры>"
        )
        xml = (
            "<Товары><Товар code=\"SYN-000000\" parentCode=\"SYN-CAT-001\" "
            "name=\"P\" type=\"t\" typeID=\"t\" "
            f'sklad="{TEST_RETAIL_WH_NAME}" skladID="{TEST_RETAIL_WH_ID}" '
            'series="" seriesID="" quantity="2.000" price="1.00"/></Товары>'
        )
        plan = plan_catalog_import_from_xml_strings(
            folders, xml, mode=ImportMode.DRY_RUN
        )
        print(
            "dry_zero_planned",
            len(plan.stocks_to_zero),
            "apply_allowed",
            plan.apply_allowed,
        )
        plan2 = plan_catalog_import_from_xml_strings(
            folders, xml, mode=ImportMode.APPLY
        )
        with transaction.atomic():
            res = apply_catalog_import(plan2)
        old_row = Stock.objects.get(product=p, store=store, onec_series_id="OLD")
        new_row = Stock.objects.get(product=p, store=store, onec_series_id="")
        print(
            {
                "old_qty": old_row.quantity,
                "old_reserved": old_row.reserved_quantity,
                "new_qty": new_row.quantity,
                "res": res,
            }
        )
    finally:
        runner.teardown_databases(old)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
