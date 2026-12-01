"""Импорт legacy public assets в VideoReview / PageGalleryImage."""

import json
import tempfile
from pathlib import Path

from django.contrib.auth.models import Group
from django.core.files.base import ContentFile
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from apps.admin_api.permissions import RINGOO_GROUP_CONTENT
from apps.content.models import PageGalleryImage, VideoReview
from apps.content.static_site_assets import import_legacy_video_reviews, import_static_page_gallery
from apps.users.models import CustomUser


class StaticSiteAssetsImportTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "otzivi").mkdir()
        (self.root / "magazins").mkdir()
        video_path = self.root / "otzivi" / "review1.mp4"
        video_path.write_bytes(
            b"\x00\x00\x00\x18ftypisom\x00\x00\x00\x01isomavc1\x00\x00\x00\x08mdat"
        )
        img_name = "store-photo.jpeg"
        img_path = self.root / "magazins" / img_name
        # Minimal JPEG
        img_path.write_bytes(
            b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
            b"\xff\xd9"
        )
        (self.root / "magazins" / "manifest.json").write_text(
            json.dumps({"images": [f"/magazins/{img_name}"]}),
            encoding="utf-8",
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_import_video_and_gallery_idempotent(self):
        first = import_legacy_video_reviews(public_root=self.root)
        self.assertEqual(len(first["created"]), 1)
        self.assertEqual(VideoReview.objects.count(), 1)
        second = import_legacy_video_reviews(public_root=self.root)
        self.assertEqual(len(second["created"]), 0)
        self.assertEqual(len(second["skipped"]), 1)

        g1 = import_static_page_gallery(public_root=self.root)
        self.assertEqual(len(g1["created"]), 1)
        self.assertEqual(
            PageGalleryImage.objects.filter(placement="stores_hero").count(),
            1,
        )
        g2 = import_static_page_gallery(public_root=self.root)
        self.assertEqual(len(g2["created"]), 0)
        self.assertEqual(len(g2["skipped"]), 1)


@override_settings(ADMIN_OTP_ENABLED=False)
class AdminStaticImportApiTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        Group.objects.get_or_create(name=RINGOO_GROUP_CONTENT)
        self.admin = CustomUser.objects.create_user(
            phone="79990000111",
            email="admin_import@example.com",
            password="Passw0rd!",
            is_staff=True,
            is_superuser=True,
        )
        self.admin.groups.add(Group.objects.get(name=RINGOO_GROUP_CONTENT))
        self.client.force_authenticate(self.admin)

        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "otzivi").mkdir()
        (self.root / "magazins").mkdir()
        (self.root / "otzivi" / "api.mp4").write_bytes(
            b"\x00\x00\x00\x18ftypisom\x00\x00\x00\x01isomavc1\x00\x00\x00\x08mdat"
        )
        (self.root / "magazins" / "a.jpeg").write_bytes(
            b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"
        )
        (self.root / "magazins" / "manifest.json").write_text(
            json.dumps({"images": ["/magazins/a.jpeg"]}),
            encoding="utf-8",
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_admin_import_endpoints(self):
        with self.settings(RINGOO_PUBLIC_CATALOG_ROOT=str(self.root)):
            v = self.client.post("/api/v1/admin/content/video-reviews/import-legacy/")
            self.assertEqual(v.status_code, 200, v.content)
            self.assertEqual(len(v.json()["created"]), 1)
            self.assertTrue(VideoReview.objects.exists())

            g = self.client.post("/api/v1/admin/content/page-gallery/import-static/")
            self.assertEqual(g.status_code, 200, g.content)
            self.assertEqual(len(g.json()["created"]), 1)
            self.assertTrue(PageGalleryImage.objects.filter(placement="stores_hero").exists())

            pub = self.client.get("/api/v1/content/page-gallery/?placement=stores_hero")
            self.assertEqual(pub.status_code, 200)
            self.assertGreaterEqual(len(pub.json()), 1)

    def test_page_gallery_delete_removes_row(self):
        row = PageGalleryImage(
            placement=PageGalleryImage.PLACEMENT_ABOUT_HERO,
            alt_text="about",
            sort_order=0,
            is_active=True,
        )
        row.image.save("g.png", ContentFile(b"not-an-image-but-ok-for-delete"), save=True)
        pk = row.pk
        delete = self.client.delete(f"/api/v1/admin/content/page-gallery/{pk}/")
        self.assertEqual(delete.status_code, 204)
        self.assertFalse(PageGalleryImage.objects.filter(pk=pk).exists())
