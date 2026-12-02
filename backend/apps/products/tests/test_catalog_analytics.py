"""Блок 11: аналитика каталога и автоподборки."""

from decimal import Decimal

from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from rest_framework.test import APIClient

from apps.products.catalog_analytics import (
    EVENT_CART,
    EVENT_PURCHASE,
    EVENT_VIEW,
    analytics_sufficient,
    fallback_popular_now,
    fallback_todays,
    get_popular_now_products,
    get_todays_products,
    invalidate_home_collection_cache,
    record_event,
)
from apps.products.models import CatalogEvent, Category, Product


class CatalogAnalyticsTests(TestCase):
    def setUp(self):
        cache.clear()
        invalidate_home_collection_cache()
        self.iphone_cat = Category.objects.create(title="iPhone", slug="iphone")
        self.samsung_cat = Category.objects.create(title="SAMSUNG", slug="samsung-2")
        self.appliances = Category.objects.create(title="6.Бытовая техника", slug="6")
        self.headphones = Category.objects.create(title="Наушники", slug="31")

        self.iphone = Product.objects.create(
            title="Apple iPhone 16 Pro 256GB",
            slug="iphone-16-pro",
            price=Decimal("100000"),
            category=self.iphone_cat,
            brand="Apple",
            is_active=True,
        )
        self.samsung = Product.objects.create(
            title="Samsung Galaxy S24 Ultra",
            slug="galaxy-s24",
            price=Decimal("90000"),
            category=self.samsung_cat,
            brand="Samsung",
            is_active=True,
        )
        self.appliance = Product.objects.create(
            title="Пылесос Ringoo Home",
            slug="vacuum-1",
            price=Decimal("15000"),
            category=self.appliances,
            is_active=True,
        )
        self.headphone = Product.objects.create(
            title="Наушники Pro",
            slug="headphones-1",
            price=Decimal("5000"),
            category=self.headphones,
            is_active=True,
        )
        self.client = APIClient()

    def test_fallback_popular_picks_iphone_samsung_appliance(self):
        products = fallback_popular_now()
        ids = {str(p.id) for p in products}
        self.assertIn(str(self.iphone.id), ids)
        self.assertIn(str(self.samsung.id), ids)
        self.assertIn(str(self.appliance.id), ids)
        self.assertEqual(len(products), 3)

    def test_fallback_todays_independent_reserve(self):
        """Резерв «Товары дня» независим: тот же trio, пересечение с popular допускается."""
        popular = fallback_popular_now()
        todays = fallback_todays()
        self.assertGreaterEqual(len(popular), 1)
        self.assertGreaterEqual(len(todays), 1)
        self.assertIn(str(self.iphone.id), {str(p.id) for p in todays})
        # При exclude резерв всё равно добирает другие товары.
        exclude = {str(p.id) for p in popular}
        todays_excl = fallback_todays(exclude_ids=exclude)
        self.assertTrue({str(p.id) for p in todays_excl}.isdisjoint(exclude))
        self.assertGreaterEqual(len(todays_excl), 1)

    def test_event_dedupe_same_session_bucket(self):
        ok1 = record_event(
            product_id=self.iphone.id,
            event_type=EVENT_VIEW,
            session_key="sess-1",
        )
        ok2 = record_event(
            product_id=self.iphone.id,
            event_type=EVENT_VIEW,
            session_key="sess-1",
        )
        self.assertTrue(ok1)
        self.assertFalse(ok2)
        self.assertEqual(CatalogEvent.objects.filter(event_type=EVENT_VIEW).count(), 1)

    def test_track_endpoint_accepts_client_events_only(self):
        url = reverse("api_v1:products:catalog-event-track")
        res = self.client.post(
            url,
            {"event_type": EVENT_VIEW, "product_id": str(self.iphone.id), "session_key": "abc"},
            format="json",
        )
        self.assertIn(res.status_code, (200, 201))
        res_bad = self.client.post(
            url,
            {
                "event_type": EVENT_PURCHASE,
                "product_id": str(self.iphone.id),
                "session_key": "abc",
            },
            format="json",
        )
        self.assertEqual(res_bad.status_code, 400)

    def test_insufficient_analytics_uses_fallback(self):
        record_event(product_id=self.iphone.id, event_type=EVENT_CART, session_key="s1")
        self.assertFalse(
            analytics_sufficient(window=__import__("datetime").timedelta(days=7), min_events=25, min_products=3)
        )
        products, mode = get_popular_now_products(use_cache=False)
        self.assertEqual(mode, "fallback")
        self.assertEqual(len(products), 3)

    def test_analytics_mode_when_enough_events(self):
        # Набираем достаточно событий по 3+ товарам.
        for i in range(10):
            record_event(
                product_id=self.iphone.id,
                event_type=EVENT_CART,
                session_key=f"a{i}",
            )
            record_event(
                product_id=self.samsung.id,
                event_type=EVENT_CART,
                session_key=f"b{i}",
            )
            record_event(
                product_id=self.headphone.id,
                event_type=EVENT_CART,
                session_key=f"c{i}",
            )
        invalidate_home_collection_cache()
        products, mode = get_popular_now_products(use_cache=False)
        self.assertIn("analytics", mode)
        self.assertGreaterEqual(len(products), 1)

    def test_todays_and_popular_fallback_never_empty(self):
        invalidate_home_collection_cache()
        popular, pmode = get_popular_now_products(use_cache=False)
        todays, tmode = get_todays_products(use_cache=False)
        self.assertEqual(pmode, "fallback")
        self.assertEqual(tmode, "fallback")
        self.assertGreaterEqual(len(popular), 3)
        self.assertGreaterEqual(len(todays), 3)
        # Независимые блоки: пересечение резервов допускается.
        self.assertIn(str(self.iphone.id), {str(p.id) for p in popular})
        self.assertIn(str(self.iphone.id), {str(p.id) for p in todays})

    def test_home_endpoints(self):
        popular_url = reverse("api_v1:products:home-popular-now")
        todays_url = reverse("api_v1:products:home-todays")
        r1 = self.client.get(popular_url)
        r2 = self.client.get(todays_url)
        self.assertEqual(r1.status_code, 200)
        self.assertEqual(r2.status_code, 200)
        self.assertLessEqual(len(r1.data["results"]), 3)
        self.assertIn("mode", r1.data)

    def test_fallback_without_iphone_category(self):
        self.iphone.is_active = False
        self.iphone.save(update_fields=["is_active"])
        products = fallback_popular_now()
        ids = {str(p.id) for p in products}
        self.assertNotIn(str(self.iphone.id), ids)
        self.assertIn(str(self.samsung.id), ids)
        self.assertGreaterEqual(len(products), 1)
        self.assertLessEqual(len(products), 3)

    def test_fallback_without_appliances_still_ok(self):
        self.appliance.is_active = False
        self.appliance.save(update_fields=["is_active"])
        products = fallback_popular_now()
        self.assertIn(str(self.iphone.id), {str(p.id) for p in products})
        self.assertNotIn(str(self.appliance.id), {str(p.id) for p in products})

    def test_analytics_overlap_between_collections_allowed(self):
        # Достаточно событий в обоих окнах → analytics; пересечение допустимо.
        for i in range(12):
            for product in (self.iphone, self.samsung, self.headphone):
                record_event(
                    product_id=product.id,
                    event_type=EVENT_CART,
                    session_key=f"ov-{product.slug}-{i}",
                )
        invalidate_home_collection_cache()
        popular, pmode = get_popular_now_products(use_cache=False)
        todays, tmode = get_todays_products(use_cache=False)
        self.assertIn("analytics", pmode)
        self.assertIn("analytics", tmode)
        # Пересечение не запрещаем (может быть пустым — тоже ок).
        self.assertGreaterEqual(len(popular), 1)
        self.assertGreaterEqual(len(todays), 1)

    def test_manual_pins_take_priority(self):
        self.headphone.show_in_popular_now = True
        self.headphone.save(update_fields=["show_in_popular_now"])
        invalidate_home_collection_cache()
        products, mode = get_popular_now_products(use_cache=False)
        self.assertIn("manual", mode)
        self.assertEqual(str(products[0].id), str(self.headphone.id))
        self.assertGreaterEqual(len(products), 3)

    def test_manual_both_blocks_independent(self):
        self.iphone.show_in_popular_now = True
        self.iphone.save(update_fields=["show_in_popular_now"])
        self.samsung.show_in_todays_products = True
        self.samsung.save(update_fields=["show_in_todays_products"])
        invalidate_home_collection_cache()
        popular, pmode = get_popular_now_products(use_cache=False)
        todays, tmode = get_todays_products(use_cache=False)
        self.assertEqual(str(popular[0].id), str(self.iphone.id))
        self.assertEqual(str(todays[0].id), str(self.samsung.id))
        self.assertIn("manual", pmode)
        self.assertIn("manual", tmode)


class PurchaseAnalyticsTests(TestCase):
    def setUp(self):
        cache.clear()
        from apps.orders.models import Order, OrderItem
        from apps.stores.models import Store

        self.Order = Order
        self.OrderItem = OrderItem
        cat = Category.objects.create(title="Cat", slug="cat-p")
        self.product = Product.objects.create(
            title="Buy Me",
            slug="buy-me",
            price=Decimal("10"),
            category=cat,
            is_active=True,
        )
        self.store = Store.objects.create(
            name="S", slug="s-p", address="a", city="c", is_active=True
        )

    def _order(self, **kwargs):
        defaults = dict(
            order_number="P-001",
            full_name="T",
            phone="+7000",
            delivery_type=self.Order.DELIVERY_PICKUP,
            payment_type=self.Order.PAYMENT_CASH,
            status=self.Order.STATUS_CLOSED,
            closure_result=self.Order.CLOSURE_COMPLETED,
            payment_status=self.Order.PAYMENT_STATUS_PAID,
            total_amount=Decimal("10"),
            store=self.store,
        )
        defaults.update(kwargs)
        order = self.Order.objects.create(**defaults)
        self.OrderItem.objects.create(
            order=order,
            product=self.product,
            product_title=self.product.title,
            quantity=1,
            price=Decimal("10"),
            item_total=Decimal("10"),
        )
        return order

    def test_purchase_only_when_fulfilled(self):
        from apps.products.catalog_analytics import record_purchase_events

        open_order = self._order(
            order_number="P-OPEN",
            status=self.Order.STATUS_NEW,
            closure_result=None,
            payment_status=self.Order.PAYMENT_STATUS_UNPAID,
        )
        self.assertEqual(record_purchase_events(open_order), 0)

        cancelled = self._order(
            order_number="P-CAN",
            closure_result=self.Order.CLOSURE_CANCELLED,
        )
        self.assertEqual(record_purchase_events(cancelled), 0)

        unpaid_online = self._order(
            order_number="P-UNP",
            payment_type=self.Order.PAYMENT_ONLINE,
            payment_status=self.Order.PAYMENT_STATUS_UNPAID,
        )
        self.assertEqual(record_purchase_events(unpaid_online), 0)

        ok = self._order(order_number="P-OK")
        self.assertEqual(record_purchase_events(ok), 1)
        self.assertEqual(CatalogEvent.objects.filter(event_type=EVENT_PURCHASE).count(), 1)

    def test_purchase_dedupe_on_reprocess(self):
        from apps.products.catalog_analytics import record_purchase_events

        order = self._order(order_number="P-DUP")
        self.assertEqual(record_purchase_events(order), 1)
        self.assertEqual(record_purchase_events(order), 0)
        self.assertEqual(
            CatalogEvent.objects.filter(event_type=EVENT_PURCHASE, order=order).count(),
            1,
        )

    def test_refund_removes_purchase_from_scoring(self):
        """
        paid+completed → purchase → refunded: событие не должно влиять на Popular/Todays.
        """
        from datetime import timedelta

        from apps.products.catalog_analytics import (
            EVENT_PURCHASE,
            POPULAR_WEIGHTS,
            _score_products,
            invalidate_home_collection_cache,
            record_purchase_events,
        )

        order = self._order(order_number="P-REF")
        self.assertEqual(record_purchase_events(order), 1)
        self.assertEqual(
            CatalogEvent.objects.filter(event_type=EVENT_PURCHASE, order=order).count(),
            1,
        )

        # До возврата purchase участвует в скоринге.
        before = _score_products(
            window=timedelta(days=7),
            weights=POPULAR_WEIGHTS,
            limit=10,
        )
        self.assertIn(self.product.id, before)

        order.payment_status = self.Order.PAYMENT_STATUS_REFUNDED
        order.save(update_fields=["payment_status", "updated_at"])

        # Сигнал отзывает purchase-события.
        self.assertEqual(
            CatalogEvent.objects.filter(event_type=EVENT_PURCHASE, order=order).count(),
            0,
        )

        invalidate_home_collection_cache()
        after = _score_products(
            window=timedelta(days=7),
            weights=POPULAR_WEIGHTS,
            limit=10,
        )
        self.assertNotIn(self.product.id, after)

    def test_scoring_excludes_refunded_purchase_even_if_row_remains(self):
        """Защитный слой: даже без revoke фильтр скоринга игнорирует refunded purchase."""
        from datetime import timedelta

        from apps.products.catalog_analytics import (
            POPULAR_WEIGHTS,
            _score_products,
            record_event,
        )
        from apps.products.models import CatalogEvent as CE

        order = self._order(order_number="P-FILT")
        # Создаём событие напрямую (минуя revoke-сигнал на save).
        CE.objects.filter(order=order).delete()
        ok = record_event(
            product_id=self.product.id,
            event_type=EVENT_PURCHASE,
            order_id=order.pk,
        )
        self.assertTrue(ok)

        # Обновляем статус без срабатывания revoke: update() в обход сигналов модели.
        self.Order.objects.filter(pk=order.pk).update(
            payment_status=self.Order.PAYMENT_STATUS_REFUNDED
        )
        self.assertEqual(
            CE.objects.filter(event_type=EVENT_PURCHASE, order_id=order.pk).count(),
            1,
        )
        ranked = _score_products(
            window=timedelta(days=7),
            weights=POPULAR_WEIGHTS,
            limit=10,
        )
        self.assertNotIn(self.product.id, ranked)


class PurchaseTransitionIntegrationTests(TestCase):
    def setUp(self):
        cache.clear()
        from apps.orders.models import Order, OrderItem
        from apps.stores.models import Store

        self.Order = Order
        self.OrderItem = OrderItem
        cat = Category.objects.create(title="CatT", slug="cat-t")
        self.product = Product.objects.create(
            title="Transit Buy",
            slug="transit-buy",
            price=Decimal("20"),
            category=cat,
            is_active=True,
        )
        self.store = Store.objects.create(
            name="ST", slug="st-t", address="a", city="c", is_active=True
        )

    def test_transition_completed_idempotent_no_duplicate_purchase(self):
        from apps.orders.services.transitions import transition_order_status

        order = self.Order.objects.create(
            order_number="P-TR-1",
            full_name="T",
            phone="+7000",
            delivery_type=self.Order.DELIVERY_PICKUP,
            payment_type=self.Order.PAYMENT_CASH,
            status=self.Order.STATUS_NEW,
            payment_status=self.Order.PAYMENT_STATUS_PAID,
            total_amount=Decimal("20"),
            store=self.store,
        )
        self.OrderItem.objects.create(
            order=order,
            product=self.product,
            product_title=self.product.title,
            quantity=1,
            price=Decimal("20"),
            item_total=Decimal("20"),
        )

        transition_order_status(
            order,
            self.Order.STATUS_CLOSED,
            closure_result=self.Order.CLOSURE_COMPLETED,
            reason="test_complete",
        )
        self.assertEqual(
            CatalogEvent.objects.filter(event_type=EVENT_PURCHASE, order=order).count(),
            1,
        )

        # Повторный переход в то же closed+completed (same_closed) — без дубля.
        transition_order_status(
            order,
            self.Order.STATUS_CLOSED,
            closure_result=self.Order.CLOSURE_COMPLETED,
            reason="test_complete_retry",
        )
        self.assertEqual(
            CatalogEvent.objects.filter(event_type=EVENT_PURCHASE, order=order).count(),
            1,
        )
