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

    def test_patch_with_cyrillic_slug_and_photo(self):
        """Production bug: существующие unicode slug ломали PATCH и загрузку фото."""
        self.manager.slug = "кундухова-елизавета"
        self.manager.save(update_fields=["slug"])
        url = f"/api/v1/admin/managers/{self.manager.pk}/"
        photo = self._jpeg("face-cyr.jpg", (50, 60, 70))
        resp = self.client.patch(
            url,
            {
                "name": self.manager.name,
                "store": str(self.store.pk),
                "slug": "кундухова-елизавета",
                "is_active": "true",
                "photo": photo,
            },
            format="multipart",
        )
        self.assertEqual(resp.status_code, 200, getattr(resp, "data", resp.content))
        self.manager.refresh_from_db()
        self.assertEqual(self.manager.slug, "кундухова-елизавета")
        self.assertTrue(bool(self.manager.photo))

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

    def _jpeg(self, name: str, color=(10, 20, 30)):
        from io import BytesIO

        from PIL import Image

        buf = BytesIO()
        Image.new("RGB", (8, 8), color=color).save(buf, format="JPEG")
        return SimpleUploadedFile(name, buf.getvalue(), content_type="image/jpeg")

    def test_clear_photo_slot(self):
        url = f"/api/v1/admin/managers/{self.manager.pk}/"
        uploaded = self.client.patch(
            url,
            {
                "name": self.manager.name,
                "store": str(self.store.pk),
                "photo": self._jpeg("face.jpg"),
            },
            format="multipart",
        )
        self.assertEqual(uploaded.status_code, 200, getattr(uploaded, "data", uploaded.content))
        self.manager.refresh_from_db()
        self.assertTrue(bool(self.manager.photo))

        cleared = self.client.patch(
            url,
            {
                "name": self.manager.name,
                "store": str(self.store.pk),
                "clear_photo": "true",
            },
            format="multipart",
        )
        self.assertEqual(cleared.status_code, 200, getattr(cleared, "data", cleared.content))
        self.manager.refresh_from_db()
        self.assertFalse(bool(self.manager.photo))

    def test_two_photos_independent_clear_and_replace(self):
        url = f"/api/v1/admin/managers/{self.manager.pk}/"
        both = self.client.patch(
            url,
            {
                "name": self.manager.name,
                "store": str(self.store.pk),
                "photo": self._jpeg("one.jpg", (1, 2, 3)),
                "photo_2": self._jpeg("two.jpg", (4, 5, 6)),
            },
            format="multipart",
        )
        self.assertEqual(both.status_code, 200, getattr(both, "data", both.content))
        self.manager.refresh_from_db()
        self.assertTrue(bool(self.manager.photo))
        self.assertTrue(bool(self.manager.photo_2))
        photo2_name = self.manager.photo_2.name

        # Удалить только первую — вторая сохраняется.
        clear1 = self.client.patch(
            url,
            {
                "name": self.manager.name,
                "store": str(self.store.pk),
                "clear_photo": "true",
            },
            format="multipart",
        )
        self.assertEqual(clear1.status_code, 200, getattr(clear1, "data", clear1.content))
        self.manager.refresh_from_db()
        self.assertFalse(bool(self.manager.photo))
        self.assertTrue(bool(self.manager.photo_2))
        self.assertEqual(self.manager.photo_2.name, photo2_name)

        # Вернуть первую и заменить её, не трогая вторую.
        replace1 = self.client.patch(
            url,
            {
                "name": self.manager.name,
                "store": str(self.store.pk),
                "photo": self._jpeg("one-new.jpg", (7, 8, 9)),
            },
            format="multipart",
        )
        self.assertEqual(replace1.status_code, 200, getattr(replace1, "data", replace1.content))
        self.manager.refresh_from_db()
        self.assertTrue(bool(self.manager.photo))
        self.assertEqual(self.manager.photo_2.name, photo2_name)

        # clear_photo вместе с новым файлом не должен стереть только что загруженное.
        replace_and_clear_flag = self.client.patch(
            url,
            {
                "name": self.manager.name,
                "store": str(self.store.pk),
                "photo": self._jpeg("one-keep.jpg", (11, 12, 13)),
                "clear_photo": "true",
            },
            format="multipart",
        )
        self.assertEqual(
            replace_and_clear_flag.status_code,
            200,
            getattr(replace_and_clear_flag, "data", replace_and_clear_flag.content),
        )
        self.manager.refresh_from_db()
        self.assertTrue(bool(self.manager.photo))
        self.assertEqual(self.manager.photo_2.name, photo2_name)

        # Удалить только вторую — первая сохраняется.
        photo1_name = self.manager.photo.name
        clear2 = self.client.patch(
            url,
            {
                "name": self.manager.name,
                "store": str(self.store.pk),
                "clear_photo_2": "true",
            },
            format="multipart",
        )
        self.assertEqual(clear2.status_code, 200, getattr(clear2, "data", clear2.content))
        self.manager.refresh_from_db()
        self.assertTrue(bool(self.manager.photo))
        self.assertEqual(self.manager.photo.name, photo1_name)
        self.assertFalse(bool(self.manager.photo_2))

    def test_clear_does_not_delete_shared_storage_file(self):
        """Если тот же storage path использует другой менеджер — файл не удаляем."""
        from django.core.files.storage import default_storage

        url = f"/api/v1/admin/managers/{self.manager.pk}/"
        uploaded = self.client.patch(
            url,
            {
                "name": self.manager.name,
                "store": str(self.store.pk),
                "photo": self._jpeg("shared.jpg", (20, 30, 40)),
            },
            format="multipart",
        )
        self.assertEqual(uploaded.status_code, 200, getattr(uploaded, "data", uploaded.content))
        self.manager.refresh_from_db()
        shared_name = self.manager.photo.name
        self.assertTrue(default_storage.exists(shared_name))

        other = Manager.objects.create(
            name="Другой Менеджер",
            slug="other-mgr",
            job_title="Консультант",
            store=self.store,
            is_active=True,
        )
        other.photo.name = shared_name
        other.save(update_fields=["photo"])

        cleared = self.client.patch(
            url,
            {
                "name": self.manager.name,
                "store": str(self.store.pk),
                "clear_photo": "true",
            },
            format="multipart",
        )
        self.assertEqual(cleared.status_code, 200, getattr(cleared, "data", cleared.content))
        self.manager.refresh_from_db()
        self.assertFalse(bool(self.manager.photo))
        self.assertTrue(default_storage.exists(shared_name))
        other.refresh_from_db()
        self.assertEqual(other.photo.name, shared_name)
