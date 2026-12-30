"""
Unit-тесты приложения stores (задачи 1.3.3, 1.3.4).
"""

from decimal import Decimal

from django.db import transaction
from django.test import TestCase, TransactionTestCase
from django.urls import reverse

from rest_framework.test import APIClient

from apps.products.models import Category, Product

from .models import Stock, Store
from .serializers import StockSerializer, StoreSerializer

# --- Сериализаторы (1.3.3) ---


class TestStoreSerializer(TestCase):
    def test_store_serializer_fields(self):
        store = Store.objects.create(
            name="Магазин 1",
            slug="store-1",
            address="ул. Ленина 1",
            city="Москва",
            phone="+79991234567",
            working_hours={"monday": "9:00-21:00"},
        )
        data = StoreSerializer(store).data
        self.assertEqual(data["id"], str(store.id))
        self.assertEqual(data["name"], "Магазин 1")
        self.assertEqual(data["slug"], "store-1")
        self.assertEqual(data["city"], "Москва")
        self.assertIsNone(data["coordinates"])

    def test_store_serializer_coordinates(self):
        store = Store.objects.create(
            name="Магазин 2",
            slug="store-2",
            address="ул. Пушкина 2",
            city="СПб",
            latitude=Decimal("55.755826"),
            longitude=Decimal("37.617299"),
        )
        data = StoreSerializer(store).data
        self.assertEqual(data["coordinates"]["latitude"], "55.755826")
        self.assertEqual(data["coordinates"]["longitude"], "37.617299")


class TestStockSerializer(TestCase):
    def test_stock_serializer_fields(self):
        store = Store.objects.create(name="Склад", slug="warehouse", address="А", city="Б")
        category = Category.objects.create(title="Кат", slug="cat")
        product = Product.objects.create(
            title="Товар",
            slug="product",
            price=Decimal("100"),
            category=category,
        )
        stock = Stock.objects.create(product=product, store=store, quantity=10, reserved_quantity=2)
        data = StockSerializer(stock).data
        self.assertEqual(str(data["product"]), str(product.id))
        self.assertEqual(str(data["store"]), str(store.id))
        self.assertEqual(data["quantity"], 10)
        self.assertEqual(data["available_quantity"], 8)


class TestStockReserveForDelivery(TestCase):
    def setUp(self):
        self.store_a = Store.objects.create(name="A", slug="sa", address="1", city="М")
        self.store_b = Store.objects.create(name="B", slug="sb", address="2", city="М")
        self.category = Category.objects.create(title="Кат", slug="cat")
        self.product = Product.objects.create(
            title="Товар",
            slug="p",
            price=Decimal("10"),
            category=self.category,
        )
        # По 2 в каждом: заказ 4 всегда требует оба склада (порядок store_id не важен).
        Stock.objects.create(product=self.product, store=self.store_a, quantity=2)
        Stock.objects.create(product=self.product, store=self.store_b, quantity=2)

    def test_reserve_splits_across_stores(self):
        with transaction.atomic():
            ok = Stock.reserve_for_delivery(self.product.id, 4)
        self.assertTrue(ok)
        a = Stock.objects.get(product=self.product, store=self.store_a)
        b = Stock.objects.get(product=self.product, store=self.store_b)
        self.assertEqual(a.reserved_quantity, 2)
        self.assertEqual(b.reserved_quantity, 2)

    def test_reserve_fails_when_not_enough_total(self):
        with transaction.atomic():
            ok = Stock.reserve_for_delivery(self.product.id, 10)
        self.assertFalse(ok)
        a = Stock.objects.get(product=self.product, store=self.store_a)
        b = Stock.objects.get(product=self.product, store=self.store_b)
        self.assertEqual(a.reserved_quantity, 0)
        self.assertEqual(b.reserved_quantity, 0)


# --- API (1.3.4) ---


class TestStoreListView(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.store_active = Store.objects.create(
            name="Активный",
            slug="active-store",
            address="А",
            city="Москва",
            is_active=True,
        )
        self.store_inactive = Store.objects.create(
            name="Неактивный",
            slug="inactive-store",
            address="Б",
            city="Москва",
            is_active=False,
        )

    def test_list_returns_only_active_by_default(self):
        url = reverse("api_v1:stores:store-list")
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertIn("results", data)
        slugs = [s["slug"] for s in data["results"]]
        self.assertIn("active-store", slugs)
        self.assertNotIn("inactive-store", slugs)

    def test_list_filter_by_city(self):
        Store.objects.create(name="В Питере", slug="spb", address="В", city="СПб", is_active=True)
        url = reverse("api_v1:stores:store-list")
        response = self.client.get(url, {"city": "СПб"})
        self.assertEqual(response.status_code, 200)
        results = response.json()["results"]
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["slug"], "spb")

    def test_list_includes_coordinates(self):
        self.store_active.latitude = Decimal("55.75")
        self.store_active.longitude = Decimal("37.61")
        self.store_active.save()
        url = reverse("api_v1:stores:store-list")
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        results = response.json()["results"]
        self.assertIsNotNone(results[0].get("coordinates"))

    def test_list_excludes_is_warehouse(self):
        Store.objects.create(
            name="Склад",
            slug="wh-only",
            address="В",
            city="Москва",
            is_active=True,
            is_warehouse=True,
            onec_warehouse_id="wh-uuid-1",
        )
        url = reverse("api_v1:stores:store-list")
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        results = response.json()["results"]
        by_slug = {s["slug"]: s for s in results}
        self.assertIn("active-store", by_slug)
        self.assertNotIn("wh-only", by_slug)
        self.assertFalse(by_slug["active-store"]["is_warehouse"])


class TestStoreDetailView(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.store = Store.objects.create(
            name="Детальный",
            slug="detail-store",
            address="Ул. 1",
            city="Город",
            is_active=True,
        )

    def test_retrieve_store(self):
        url = reverse("api_v1:stores:store-detail", kwargs={"pk": self.store.pk})
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["slug"], "detail-store")
        self.assertIn("coordinates", data)

    def test_retrieve_warehouse_returns_404(self):
        wh = Store.objects.create(
            name="Склад",
            slug="only-wh",
            address="А",
            city="Город",
            is_active=True,
            is_warehouse=True,
            onec_warehouse_id="wh-detail-1",
        )
        url = reverse("api_v1:stores:store-detail", kwargs={"pk": wh.pk})
        response = self.client.get(url)
        self.assertEqual(response.status_code, 404)


class TestStockListView(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.store = Store.objects.create(name="Склад", slug="wh", address="А", city="Б", is_active=True)
        category = Category.objects.create(title="Кат", slug="cat")
        self.product = Product.objects.create(
            title="Товар",
            slug="prod",
            price=Decimal("50"),
            category=category,
        )
        Stock.objects.create(product=self.product, store=self.store, quantity=5)

    def test_list_stock_in_store(self):
        url = reverse("api_v1:stores:store-stock", kwargs={"pk": self.store.pk})
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertIn("results", data)
        self.assertEqual(len(data["results"]), 1)
        self.assertEqual(data["results"][0]["quantity"], 5)


class TestProductStockView(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.store1 = Store.objects.create(name="М1", slug="m1", address="А", city="Москва", is_active=True)
        self.store2 = Store.objects.create(name="М2", slug="m2", address="Б", city="Москва", is_active=True)
        category = Category.objects.create(title="Кат", slug="cat")
        self.product = Product.objects.create(
            title="Товар",
            slug="prod",
            price=Decimal("100"),
            category=category,
        )
        Stock.objects.create(product=self.product, store=self.store1, quantity=3)
        Stock.objects.create(product=self.product, store=self.store2, quantity=7)

    def test_list_product_stock_in_all_stores(self):
        url = reverse("api_v1:products:product-stock", kwargs={"pk": self.product.pk})
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertIn("results", data)
        self.assertEqual(len(data["results"]), 2)
        quantities = {r["store"]: r["quantity"] for r in data["results"]}
        self.assertEqual(quantities[str(self.store1.id)], 3)
        self.assertEqual(quantities[str(self.store2.id)], 7)

    def test_list_product_stock_excludes_warehouse(self):
        wh = Store.objects.create(
            name="WH",
            slug="m-wh",
            address="В",
            city="Москва",
            is_active=True,
            is_warehouse=True,
            onec_warehouse_id="wh-stock-1",
        )
        Stock.objects.create(product=self.product, store=wh, quantity=99)
        url = reverse("api_v1:products:product-stock", kwargs={"pk": self.product.pk})
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        store_ids = {r["store"] for r in response.json()["results"]}
        self.assertIn(str(self.store1.id), store_ids)
        self.assertNotIn(str(wh.id), store_ids)
        # Остаток склада по-прежнему учитывается в агрегированном наличии.
        self.assertGreaterEqual(Stock.available_quantity_retail(self.product.pk), 99)

    def test_hides_stores_with_zero_or_reserved_only(self):
        store_zero = Store.objects.create(
            name="Zero", slug="m-zero", address="Г", city="Москва", is_active=True
        )
        store_reserved = Store.objects.create(
            name="Reserved", slug="m-res", address="Д", city="Москва", is_active=True
        )
        Stock.objects.create(product=self.product, store=store_zero, quantity=0)
        Stock.objects.create(
            product=self.product,
            store=store_reserved,
            quantity=5,
            reserved_quantity=5,
        )
        url = reverse("api_v1:products:product-stock", kwargs={"pk": self.product.pk})
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        store_ids = {r["store"] for r in response.json()["results"]}
        self.assertNotIn(str(store_zero.id), store_ids)
        self.assertNotIn(str(store_reserved.id), store_ids)
        self.assertIn(str(self.store1.id), store_ids)
        self.assertIn(str(self.store2.id), store_ids)


class TestStoreSlugAndSchedule(TestCase):
    def test_auto_slug_from_russian_name(self):
        store = Store.objects.create(
            name="Магазин Центр",
            slug="",
            address="ул. 1",
            city="Владикавказ",
        )
        self.assertEqual(store.slug, "magazin-centr")

    def test_existing_slug_not_changed_on_rename(self):
        store = Store.objects.create(
            name="Старое имя",
            slug="old-slug",
            address="ул. 1",
            city="Владикавказ",
        )
        store.name = "Новое имя"
        store.save()
        store.refresh_from_db()
        self.assertEqual(store.slug, "old-slug")

    def test_unique_slug_suffix(self):
        Store.objects.create(name="Магазин Центр", slug="magazin-centr", address="A", city="B")
        store2 = Store.objects.create(name="Магазин Центр", slug="", address="C", city="D")
        self.assertEqual(store2.slug, "magazin-centr-2")

    def test_empty_working_hours_filled_daily_10_20(self):
        store = Store.objects.create(
            name="Часы",
            slug="hours-store",
            address="A",
            city="B",
            working_hours={},
        )
        store.refresh_from_db()
        self.assertEqual(store.working_hours["monday"], "10:00-20:00")
        self.assertEqual(store.working_hours["sunday"], "10:00-20:00")


class TestStoreAdminSlugReadonly(TestCase):
    def test_slug_readonly_only_when_editing_existing(self):
        from django.contrib.admin.sites import AdminSite
        from django.test import RequestFactory

        from .admin import StoreAdmin

        store = Store.objects.create(
            name="Admin Slug",
            slug="admin-slug-keep",
            address="A",
            city="B",
        )
        request = RequestFactory().get("/admin/stores/store/")
        ma = StoreAdmin(Store, AdminSite())
        self.assertIn("slug", ma.get_readonly_fields(request, obj=store))
        self.assertNotIn("slug", ma.get_readonly_fields(request, obj=None))

    def test_rename_keeps_slug(self):
        store = Store.objects.create(
            name="Was",
            slug="keep-this-slug",
            address="A",
            city="B",
        )
        store.name = "Became"
        store.save()
        store.refresh_from_db()
        self.assertEqual(store.slug, "keep-this-slug")


class TestMigration0010WorkingHoursReversible(TransactionTestCase):
    """Прямой и обратный прогон функций 0010 (DDL бэкап-таблицы)."""

    def test_forward_and_backward_restore_per_store(self):
        import importlib

        from django.apps import apps
        from django.db import connection

        mig = importlib.import_module(
            "apps.stores.migrations.0010_set_daily_working_hours_10_20"
        )
        BACKUP_TABLE = mig.BACKUP_TABLE
        DAILY_10_20 = mig.DAILY_10_20
        WEEKDAYS = mig.WEEKDAYS
        forwards = mig.forwards
        backwards = mig.backwards

        wh_a = {day: "09:00-18:00" for day in WEEKDAYS}
        wh_b = {
            "monday": "11:00-19:00",
            "tuesday": "11:00-19:00",
            "wednesday": "12:00-20:00",
        }
        a = Store.objects.create(
            name="Mig A",
            slug="mig-a-rev",
            address="1",
            city="X",
            working_hours=wh_a,
        )
        b = Store.objects.create(
            name="Mig B",
            slug="mig-b-rev",
            address="2",
            city="X",
            working_hours=wh_b,
        )
        c = Store.objects.create(
            name="Mig C",
            slug="mig-c-rev",
            address="3",
            city="X",
            working_hours={"friday": "10:00-16:00"},
        )
        # Пустой график: save() модели подставит daily — зафиксируем «исходное» после create.
        d = Store.objects.create(
            name="Mig D",
            slug="mig-d-rev",
            address="4",
            city="X",
            working_hours={"sunday": "closed"},
        )
        original = {
            str(a.pk): dict(a.working_hours),
            str(b.pk): dict(b.working_hours),
            str(c.pk): dict(c.working_hours),
            str(d.pk): dict(d.working_hours),
        }

        with connection.constraint_checks_disabled():
            with connection.schema_editor() as schema_editor:
                forwards(apps, schema_editor)

        for store in (a, b, c, d):
            store.refresh_from_db()
            self.assertEqual(store.working_hours, DAILY_10_20)

        with connection.cursor() as cursor:
            cursor.execute(f"SELECT COUNT(*) FROM {BACKUP_TABLE}")
            self.assertEqual(cursor.fetchone()[0], 4)

        with connection.constraint_checks_disabled():
            with connection.schema_editor() as schema_editor:
                backwards(apps, schema_editor)

        for store in (a, b, c, d):
            store.refresh_from_db()
            self.assertEqual(store.working_hours, original[str(store.pk)])

        self.assertNotIn(BACKUP_TABLE, connection.introspection.table_names())


class TestPublicStockAvailabilityFilter(TestCase):
    def setUp(self):
        self.category = Category.objects.create(title="Кат", slug="cat-avail")
        self.product = Product.objects.create(
            title="Товар",
            slug="prod-avail",
            price=Decimal("10"),
            category=self.category,
        )
        self.ok = Store.objects.create(name="OK", slug="ok", address="1", city="М", is_active=True)
        self.zero = Store.objects.create(
            name="Z", slug="z", address="2", city="М", is_active=True
        )
        Stock.objects.create(product=self.product, store=self.ok, quantity=3, reserved_quantity=1)
        Stock.objects.create(product=self.product, store=self.zero, quantity=2, reserved_quantity=2)

    def test_aggregated_public_stock_for_product(self):
        rows = Stock.aggregated_public_stock_for_product(self.product.id)
        store_ids = {r["store"] for r in rows}
        self.assertEqual(store_ids, {str(self.ok.id)})
        self.assertEqual(rows[0]["available_quantity"], 2)
