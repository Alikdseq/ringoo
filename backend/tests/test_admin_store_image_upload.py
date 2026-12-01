"""
Admin API: загрузка / список / удаление фотографий магазинов.
"""

import uuid
from io import BytesIO

from django.contrib.auth.models import Group
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from PIL import Image
from rest_framework.test import APIClient

from apps.admin_api.permissions import RINGOO_GROUP_CATALOG, RINGOO_GROUP_STORES
from apps.stores.models import Store, StoreImage
from apps.users.models import CustomUser


def _valid_jpeg(name="store.jpg"):
    buf = BytesIO()
    Image.new("RGB", (8, 8), color=(20, 160, 80)).save(buf, format="JPEG")
    return SimpleUploadedFile(name, buf.getvalue(), content_type="image/jpeg")


@override_settings(ADMIN_OTP_ENABLED=False)
class AdminStoreImageUploadTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        Group.objects.get_or_create(name=RINGOO_GROUP_STORES)
        Group.objects.get_or_create(name=RINGOO_GROUP_CATALOG)

        self.stores_staff = CustomUser.objects.create_user(
            phone="79002220001",
            password="pass12345",
            is_staff=True,
        )
        self.stores_staff.groups.add(Group.objects.get(name=RINGOO_GROUP_STORES))

        self.catalog_staff = CustomUser.objects.create_user(
            phone="79002220002",
            password="pass12345",
            is_staff=True,
        )
        self.catalog_staff.groups.add(Group.objects.get(name=RINGOO_GROUP_CATALOG))

        self.store = Store.objects.create(
            name="Store Photo A",
            slug="store-photo-a",
            city="Владикавказ",
            address="ул. Тестовая, 1",
            is_active=True,
        )
        self.other = Store.objects.create(
            name="Store Photo B",
            slug="store-photo-b",
            city="Владикавказ",
            address="ул. Тестовая, 2",
            is_active=True,
        )

    def test_upload_image_binds_to_store_and_returns_url(self):
        self.client.force_authenticate(self.stores_staff)
        resp = self.client.post(
            f"/api/v1/admin/stores/{self.store.pk}/images/",
            {"image": _valid_jpeg(), "alt_text": "витрина"},
            format="multipart",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        body = resp.json()
        self.assertEqual(str(body["store"]), str(self.store.pk))
        self.assertTrue(body.get("image_url"))
        self.assertEqual(body.get("alt_text"), "витрина")
        self.assertEqual(StoreImage.objects.filter(store=self.store).count(), 1)
        self.assertEqual(StoreImage.objects.filter(store=self.other).count(), 0)

    def test_list_images_returns_plain_array_not_paginated(self):
        StoreImage.objects.create(store=self.store, image=_valid_jpeg("a.jpg"), sort_order=0)
        StoreImage.objects.create(store=self.store, image=_valid_jpeg("b.jpg"), sort_order=1)
        self.client.force_authenticate(self.stores_staff)
        resp = self.client.get(f"/api/v1/admin/stores/{self.store.pk}/images/")
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertIsInstance(body, list)
        self.assertEqual(len(body), 2)
        self.assertNotIn("results", body if isinstance(body, dict) else {})

    def test_upload_rejects_non_image(self):
        self.client.force_authenticate(self.stores_staff)
        bad = SimpleUploadedFile("note.txt", b"not-an-image", content_type="text/plain")
        resp = self.client.post(
            f"/api/v1/admin/stores/{self.store.pk}/images/",
            {"image": bad},
            format="multipart",
        )
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(StoreImage.objects.filter(store=self.store).count(), 0)

    def test_upload_forbidden_without_stores_group(self):
        self.client.force_authenticate(self.catalog_staff)
        resp = self.client.post(
            f"/api/v1/admin/stores/{self.store.pk}/images/",
            {"image": _valid_jpeg()},
            format="multipart",
        )
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(StoreImage.objects.count(), 0)

    def test_delete_wrong_store_keeps_image(self):
        image = StoreImage.objects.create(store=self.store, image=_valid_jpeg("keep.jpg"))
        self.client.force_authenticate(self.stores_staff)
        resp = self.client.delete(f"/api/v1/admin/stores/{self.other.pk}/images/{image.pk}/")
        self.assertEqual(resp.status_code, 404)
        self.assertTrue(StoreImage.objects.filter(pk=image.pk, store=self.store).exists())

    def test_get_uploaded_image_in_list(self):
        self.client.force_authenticate(self.stores_staff)
        create = self.client.post(
            f"/api/v1/admin/stores/{self.store.pk}/images/",
            {"image": _valid_jpeg("listed.jpg")},
            format="multipart",
        )
        self.assertEqual(create.status_code, 201)
        image_id = create.json()["id"]
        listed = self.client.get(f"/api/v1/admin/stores/{self.store.pk}/images/")
        self.assertEqual(listed.status_code, 200)
        ids = [row["id"] for row in listed.json()]
        self.assertIn(image_id, ids)

    def test_delete_missing_uuid_404(self):
        self.client.force_authenticate(self.stores_staff)
        resp = self.client.delete(
            f"/api/v1/admin/stores/{self.store.pk}/images/{uuid.uuid4()}/"
        )
        self.assertEqual(resp.status_code, 404)
