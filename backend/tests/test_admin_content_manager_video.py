"""Собственная /admin API: manager-ratings и video-reviews."""

from decimal import Decimal

from django.contrib.auth.models import Group
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from apps.admin_api.permissions import RINGOO_GROUP_CONTENT
from apps.content.models import VideoReview
from apps.orders.models import ManagerRating, Order
from apps.stores.models import Manager, Store
from apps.users.models import CustomUser


@override_settings(ADMIN_OTP_ENABLED=False)
class AdminManagerRatingAndVideoReviewTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        Group.objects.get_or_create(name=RINGOO_GROUP_CONTENT)
        self.admin = CustomUser.objects.create_user(
            phone="79990000099",
            email="admin_content@example.com",
            password="Passw0rd!",
            is_staff=True,
            is_superuser=True,
        )
        self.admin.groups.add(Group.objects.get(name=RINGOO_GROUP_CONTENT))

        self.store = Store.objects.create(
            name="Тест магазин",
            slug="test-admin-store",
            address="ул. Тест, 1",
            city="Владикавказ",
            is_active=True,
        )
        self.manager = Manager.objects.create(
            name="Тест Менеджер",
            slug="test-admin-manager",
            store=self.store,
            is_active=True,
            order=0,
        )
        self.order = Order.objects.create(
            order_number="ORD-ADMIN-RATE-1",
            full_name="Иван Тестов",
            phone="79991112233",
            delivery_type="pickup",
            payment_type="cash",
            store=self.store,
            total_amount=Decimal("1000.00"),
            delivery_cost=Decimal("0"),
            consent_personal_data=True,
        )
        self.rating = ManagerRating.objects.create(
            order=self.order,
            manager=self.manager,
            rating=5,
            comment="Отличный сервис",
        )
        self.client.force_authenticate(self.admin)

    def test_manager_ratings_list_shows_site_reviews(self):
        resp = self.client.get("/api/v1/admin/content/manager-ratings/")
        self.assertEqual(resp.status_code, 200, resp.content)
        results = resp.json().get("results", resp.json())
        self.assertTrue(any(str(r["id"]) == str(self.rating.id) for r in results))
        row = next(r for r in results if str(r["id"]) == str(self.rating.id))
        self.assertEqual(row["comment"], "Отличный сервис")
        self.assertEqual(row["rating"], 5)
        self.assertEqual(row["manager_name"], "Тест Менеджер")
        self.assertEqual(row["author_name"], "Иван Тестов")

    def test_manager_rating_delete_removes_from_summary(self):
        resp = self.client.delete(f"/api/v1/admin/content/manager-ratings/{self.rating.id}/")
        self.assertEqual(resp.status_code, 204)
        self.assertFalse(ManagerRating.objects.filter(pk=self.rating.id).exists())
        summary = self.client.get("/api/v1/orders/ratings-summary/")
        self.assertEqual(summary.status_code, 200)
        self.assertEqual(summary.json().get("count") or 0, 0)
        recent = summary.json().get("recent") or []
        self.assertFalse(any((r.get("comment") == "Отличный сервис") for r in recent))

    def test_video_review_create_list_and_delete(self):
        video = SimpleUploadedFile(
            "stand.mp4",
            b"\x00\x00\x00\x18ftypisom\x00\x00\x00\x01isomavc1\x00\x00\x00\x08mdat",
            content_type="video/mp4",
        )
        create = self.client.post(
            "/api/v1/admin/content/video-reviews/create/",
            {
                "author_name": "Автор стенда",
                "title": "Видео тест",
                "sort_order": 1,
                "is_active": True,
                "video": video,
            },
            format="multipart",
        )
        self.assertEqual(create.status_code, 201, create.content)
        body = create.json()
        vr_id = body["id"]
        self.assertTrue(VideoReview.objects.filter(pk=vr_id, is_active=True).exists())

        pub = self.client.get("/api/v1/content/video-reviews/")
        self.assertEqual(pub.status_code, 200)
        self.assertTrue(any(str(r["id"]) == str(vr_id) for r in pub.json()))

        hide = self.client.patch(
            f"/api/v1/admin/content/video-reviews/{vr_id}/",
            {"is_active": False},
            format="multipart",
        )
        self.assertEqual(hide.status_code, 200, hide.content)
        pub2 = self.client.get("/api/v1/content/video-reviews/")
        self.assertFalse(any(str(r["id"]) == str(vr_id) for r in pub2.json()))

        delete = self.client.delete(f"/api/v1/admin/content/video-reviews/{vr_id}/")
        self.assertEqual(delete.status_code, 204)
        self.assertFalse(VideoReview.objects.filter(pk=vr_id).exists())
