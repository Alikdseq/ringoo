"""Admin soft-delete заказа: скрытие без каскада платежей."""

from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.admin_api.permissions import RINGOO_GROUP_ORDERS
from apps.orders.models import Order
from apps.stores.models import Store

User = get_user_model()


class OrderAdminSoftDeleteTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.admin = User.objects.create_user(
            username="adm-orders",
            email="adm-orders@example.com",
            password="Pass12345!",
            phone="+79002220001",
            is_staff=True,
        )
        group, _ = Group.objects.get_or_create(name=RINGOO_GROUP_ORDERS)
        self.admin.groups.add(group)
        self.store = Store.objects.create(
            name="S", slug="s-soft-del", city="C", address="A", is_active=True
        )
        self.order = Order.objects.create(
            user=None,
            order_number="ORD-SOFT-1",
            full_name="Client",
            phone="+79002220002",
            delivery_type="pickup",
            store=self.store,
            payment_type="cash",
            status="closed",
            closure_result="completed",
            total_amount=Decimal("100.00"),
            delivery_cost=Decimal("0"),
            consent_personal_data=True,
        )

    def test_soft_delete_hides_from_list(self):
        self.client.force_authenticate(self.admin)
        resp = self.client.delete(f"/api/v1/admin/orders/{self.order.id}/")
        self.assertEqual(resp.status_code, 204, resp.content)
        self.order.refresh_from_db()
        self.assertIsNotNone(self.order.admin_deleted_at)

        listed = self.client.get("/api/v1/admin/orders/")
        self.assertEqual(listed.status_code, 200)
        ids = [row["id"] for row in listed.json()["results"]]
        self.assertNotIn(str(self.order.id), ids)

    def test_requires_auth(self):
        resp = self.client.delete(f"/api/v1/admin/orders/{self.order.id}/")
        self.assertEqual(resp.status_code, 401)
        self.order.refresh_from_db()
        self.assertIsNone(self.order.admin_deleted_at)

    def test_idempotent_when_already_hidden(self):
        self.order.admin_deleted_at = timezone.now()
        self.order.save(update_fields=["admin_deleted_at", "updated_at"])
        self.client.force_authenticate(self.admin)
        # queryset excludes soft-deleted → 404
        resp = self.client.delete(f"/api/v1/admin/orders/{self.order.id}/")
        self.assertEqual(resp.status_code, 404)
