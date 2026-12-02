"""Воспроизведение PATCH менеджера через multipart/FormData (админка)."""

from __future__ import annotations

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from apps.stores.models import Manager, Store

User = get_user_model()


@override_settings(ADMIN_OTP_ENABLED=False)
class ManagerMultipartUpdateTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            phone="79007778899",
            password="pass",
            is_staff=True,
            is_superuser=True,
        )
        self.store = Store.objects.create(
            name="Store A",
            slug="store-a-mgr",
            address="Addr",
            city="City",
            is_active=True,
        )
        self.manager = Manager.objects.create(
            name="Иванов Иван",
            slug="ivanov-ivan",
            job_title="Консультант",
            bio="bio",
            store=self.store,
            is_active=True,
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

    def test_patch_name_via_multipart_formdata(self):
        url = f"/api/v1/admin/managers/{self.manager.pk}/"
        resp = self.client.patch(
            url,
            {
                "name": "Петров Пётр Петрович",
                "store": str(self.store.pk),
                "slug": "ivanov-ivan",
                "job_title": "Старший консультант",
                "bio": "обновлено",
                "is_active": "true",
                "photo_alt": "",
                "photo_2_alt": "",
            },
            format="multipart",
        )
        self.assertEqual(resp.status_code, 200, getattr(resp, "data", resp.content))
        self.manager.refresh_from_db()
        self.assertEqual(self.manager.name, "Петров Пётр Петрович")
        self.assertEqual(self.manager.job_title, "Старший консультант")
        self.assertEqual(self.manager.bio, "обновлено")

    def test_patch_with_photo_file(self):
        from io import BytesIO

        from PIL import Image

        buf = BytesIO()
        Image.new("RGB", (8, 8), color=(20, 40, 60)).save(buf, format="JPEG")
        photo = SimpleUploadedFile("face.jpg", buf.getvalue(), content_type="image/jpeg")
        url = f"/api/v1/admin/managers/{self.manager.pk}/"
        resp = self.client.patch(
            url,
            {
                "name": "Иванов Иван Иванович",
                "store": str(self.store.pk),
                "slug": "ivanov-ivan",
                "is_active": "true",
                "photo": photo,
            },
            format="multipart",
        )
        self.assertEqual(resp.status_code, 200, getattr(resp, "data", resp.content))
        self.manager.refresh_from_db()
        self.assertTrue(bool(self.manager.photo))

    def test_json_content_type_with_form_body_is_rejected_or_empty(self):
        """Симуляция бага: Content-Type application/json при form-полях."""
        url = f"/api/v1/admin/managers/{self.manager.pk}/"
        # DRF JSONParser не разберёт multipart body — обычно 415 или пустые поля → 400.
        resp = self.client.generic(
            "PATCH",
            url,
            data="name=Bad&store=%s" % self.store.pk,
            content_type="application/json",
        )
        self.assertIn(resp.status_code, (400, 415))
        self.manager.refresh_from_db()
        self.assertEqual(self.manager.name, "Иванов Иван")

    def test_create_via_multipart_formdata(self):
        url = "/api/v1/admin/managers/create/"
        resp = self.client.post(
            url,
            {
                "name": "Сидоров Сидор",
                "store": str(self.store.pk),
                "job_title": "Консультант",
                "bio": "",
                "is_active": "true",
            },
            format="multipart",
        )
        self.assertEqual(resp.status_code, 201, getattr(resp, "data", resp.content))
        created = Manager.objects.get(pk=resp.data["id"])
        self.assertEqual(created.name, "Сидоров Сидор")
        self.assertTrue(created.slug)
