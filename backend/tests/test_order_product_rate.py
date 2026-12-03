"""Оценка товара: только владелец + завершённый заказ + позиция заказа."""

from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from apps.content.models import Review
from apps.orders.models import Order, OrderItem
from apps.products.models import Category, Product
from apps.stores.models import Store

User = get_user_model()


class OrderProductRateTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.user = User.objects.create_user(
            username="buyer",
            email="buyer@example.com",
            password="Pass12345!",
            phone="+79002220001",
            first_name="Buyer",
        )
        self.other = User.objects.create_user(
            username="other",
            email="other@example.com",
            password="Pass12345!",
            phone="+79002220002",
        )
        self.store = Store.objects.create(
            name="Store PR",
            slug="store-product-rate",
            city="C",
            address="A",
            is_active=True,
        )
        self.category = Category.objects.create(title="Cat", slug="pr-cat")
        self.product = Product.objects.create(
            title="Phone",
            slug="pr-phone",
            price=Decimal("1000.00"),
            category=self.category,
            is_active=True,
            rating=0.0,
            reviews_count=0,
        )
        self.other_product = Product.objects.create(
            title="Other",
            slug="pr-other",
            price=Decimal("500.00"),
            category=self.category,
            is_active=True,
        )

    def _order(self, **kwargs):
        defaults = dict(
            user=self.user,
            order_number="ORD-PR-001",
            full_name="Buyer",
            phone="+79002220001",
            delivery_type="pickup",
            store=self.store,
            payment_type="cash",
            status=Order.STATUS_CLOSED,
            closure_result=Order.CLOSURE_COMPLETED,
            total_amount=Decimal("1000.00"),
            delivery_cost=Decimal("0"),
            consent_personal_data=True,
        )
        defaults.update(kwargs)
        return Order.objects.create(**defaults)

    def _item(self, order, product=None, **kwargs):
        product = product or self.product
        defaults = dict(
            order=order,
            product=product,
            product_title=product.title,
            quantity=1,
            price=product.price,
            item_total=product.price,
        )
        defaults.update(kwargs)
        return OrderItem.objects.create(**defaults)

    def test_unauthenticated_rejected(self):
        order = self._order()
        item = self._item(order)
        resp = self.client.post(
            "/api/v1/orders/product-rate/",
            {"order_item_id": str(item.id), "rating": 5},
            format="json",
        )
        self.assertEqual(resp.status_code, 401)

    def test_rejects_non_fulfilled_order(self):
        order = self._order(
            status=Order.STATUS_PROCESSING,
            closure_result=None,
            order_number="ORD-PR-PROC",
        )
        item = self._item(order)
        self.client.force_authenticate(self.user)
        resp = self.client.post(
            "/api/v1/orders/product-rate/",
            {"order_item_id": str(item.id), "rating": 5},
            format="json",
        )
        self.assertEqual(resp.status_code, 400)

    def test_rejects_cancelled_order(self):
        order = self._order(
            status=Order.STATUS_CLOSED,
            closure_result=Order.CLOSURE_CANCELLED,
            order_number="ORD-PR-CANC",
        )
        item = self._item(order)
        self.client.force_authenticate(self.user)
        resp = self.client.post(
            "/api/v1/orders/product-rate/",
            {"order_item_id": str(item.id), "rating": 4},
            format="json",
        )
        self.assertEqual(resp.status_code, 400)

    def test_rejects_foreign_order_item(self):
        order = self._order()
        item = self._item(order)
        self.client.force_authenticate(self.other)
        resp = self.client.post(
            "/api/v1/orders/product-rate/",
            {"order_item_id": str(item.id), "rating": 5},
            format="json",
        )
        self.assertEqual(resp.status_code, 404)

    def test_rejects_invalid_rating(self):
        order = self._order(order_number="ORD-PR-RATE")
        item = self._item(order)
        self.client.force_authenticate(self.user)
        resp = self.client.post(
            "/api/v1/orders/product-rate/",
            {"order_item_id": str(item.id), "rating": 6},
            format="json",
        )
        self.assertEqual(resp.status_code, 400)

    def test_create_verified_approved_optional_comment_and_recalc(self):
        order = self._order(order_number="ORD-PR-OK")
        item = self._item(order)
        self.client.force_authenticate(self.user)
        resp = self.client.post(
            "/api/v1/orders/product-rate/",
            {"order_item_id": str(item.id), "rating": 5},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        body = resp.json()
        self.assertEqual(body["rating"], 5)
        self.assertTrue(body["is_verified_purchase"])
        review = Review.objects.get(pk=body["id"])
        self.assertEqual(review.user_id, self.user.id)
        self.assertTrue(review.is_approved)
        self.assertTrue(review.is_verified_purchase)
        self.assertEqual(review.order_item_id, item.id)
        self.assertEqual(review.product_id, self.product.id)
        self.product.refresh_from_db()
        self.assertEqual(self.product.reviews_count, 1)
        self.assertEqual(float(self.product.rating), 5.0)

        detail = self.client.get(f"/api/v1/orders/{order.id}/")
        self.assertEqual(detail.status_code, 200)
        item_data = detail.json()["items"][0]
        self.assertFalse(item_data["can_rate_product"])
        self.assertEqual(item_data["product_review"]["rating"], 5)

    def test_rejects_duplicate_and_ignores_client_user_spoof(self):
        order = self._order(order_number="ORD-PR-DUP")
        item = self._item(order)
        self.client.force_authenticate(self.user)
        first = self.client.post(
            "/api/v1/orders/product-rate/",
            {
                "order_item_id": str(item.id),
                "rating": 4,
                "comment": "ok",
                "user_id": str(self.other.id),
                "is_verified_purchase": False,
                "product": str(self.other_product.id),
            },
            format="json",
        )
        self.assertEqual(first.status_code, 201, first.content)
        review = Review.objects.get()
        self.assertEqual(review.user_id, self.user.id)
        self.assertTrue(review.is_verified_purchase)
        self.assertEqual(review.product_id, self.product.id)

        dup = self.client.post(
            "/api/v1/orders/product-rate/",
            {"order_item_id": str(item.id), "rating": 1},
            format="json",
        )
        self.assertEqual(dup.status_code, 400)
        self.assertEqual(Review.objects.count(), 1)

    def test_legacy_review_preserved_and_admin_delete_recalculates(self):
        legacy = Review.objects.create(
            product=self.product,
            name="Legacy",
            email="legacy@example.com",
            rating=3,
            comment="old",
            is_approved=True,
            is_verified_purchase=False,
        )
        self.product.refresh_from_db()
        self.assertEqual(self.product.reviews_count, 1)
        self.assertEqual(float(self.product.rating), 3.0)

        order = self._order(order_number="ORD-PR-LEG")
        item = self._item(order)
        self.client.force_authenticate(self.user)
        created = self.client.post(
            "/api/v1/orders/product-rate/",
            {"order_item_id": str(item.id), "rating": 5, "comment": "new"},
            format="json",
        )
        self.assertEqual(created.status_code, 201, created.content)
        self.product.refresh_from_db()
        self.assertEqual(self.product.reviews_count, 2)
        self.assertEqual(float(self.product.rating), 4.0)

        new_id = created.json()["id"]
        Review.objects.get(pk=new_id).delete()
        self.product.refresh_from_db()
        self.assertEqual(self.product.reviews_count, 1)
        self.assertEqual(float(self.product.rating), 3.0)
        self.assertTrue(Review.objects.filter(pk=legacy.id).exists())
        order.refresh_from_db()
        self.assertEqual(order.status, Order.STATUS_CLOSED)
        self.assertTrue(OrderItem.objects.filter(pk=item.id).exists())
        self.assertTrue(Product.objects.filter(pk=self.product.id).exists())

    def test_public_create_endpoint_removed(self):
        self.client.force_authenticate(self.user)
        resp = self.client.post(
            "/api/v1/content/reviews/",
            {
                "product": str(self.product.id),
                "rating": 5,
                "comment": "bypass",
            },
            format="json",
        )
        self.assertIn(resp.status_code, (405, 403))
        self.assertEqual(Review.objects.count(), 0)

    def test_same_product_different_orders_allowed(self):
        o1 = self._order(order_number="ORD-PR-A")
        o2 = self._order(order_number="ORD-PR-B")
        i1 = self._item(o1)
        i2 = self._item(o2)
        self.client.force_authenticate(self.user)
        r1 = self.client.post(
            "/api/v1/orders/product-rate/",
            {"order_item_id": str(i1.id), "rating": 5},
            format="json",
        )
        r2 = self.client.post(
            "/api/v1/orders/product-rate/",
            {"order_item_id": str(i2.id), "rating": 3},
            format="json",
        )
        self.assertEqual(r1.status_code, 201, r1.content)
        self.assertEqual(r2.status_code, 201, r2.content)
        self.assertEqual(Review.objects.filter(product=self.product).count(), 2)
        self.product.refresh_from_db()
        self.assertEqual(self.product.reviews_count, 2)
        self.assertEqual(float(self.product.rating), 4.0)
