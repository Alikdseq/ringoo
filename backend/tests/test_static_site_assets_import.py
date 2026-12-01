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
from apps.content.static_site_assets import (
    _LEGACY_FAKE_AUTHOR,
    _LEGACY_FAKE_QUOTE,
    import_legacy_video_reviews,
    import_static_page_gallery,
)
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

    def test_import_video_without_fabricated_author_or_quote(self):
        first = import_legacy_video_reviews(public_root=self.root)
        self.assertEqual(len(first["created"]), 1)
        self.assertEqual(len(first["errors"]), 0)
        vr = VideoReview.objects.get()
        self.assertEqual(vr.author_name, "")
        self.assertEqual(vr.quote, "")
        self.assertNotEqual(vr.author_name, _LEGACY_FAKE_AUTHOR)
        self.assertNotEqual(vr.quote, _LEGACY_FAKE_QUOTE)
        self.assertTrue(vr.title.startswith("legacy:otzivi/"))
        self.assertTrue(vr.video.name)

        # Исходный файл на месте.
        self.assertTrue((self.root / "otzivi" / "review1.mp4").is_file())

        second = import_legacy_video_reviews(public_root=self.root)
        self.assertEqual(len(second["created"]), 0)
        self.assertEqual(len(second["skipped"]), 1)
        self.assertEqual(VideoReview.objects.count(), 1)

    def test_reimport_clears_previous_fake_labels_only_on_legacy_rows(self):
        marker = "legacy:otzivi/review1.mp4"
        legacy = VideoReview(
            title=marker,
            author_name=_LEGACY_FAKE_AUTHOR,
            quote=_LEGACY_FAKE_QUOTE,
            sort_order=0,
            is_active=True,
        )
        legacy.video.save(
            "review1.mp4",
            ContentFile(
                b"\x00\x00\x00\x18ftypisom\x00\x00\x00\x01isomavc1\x00\x00\x00\x08mdat"
            ),
            save=True,
        )
        manual = VideoReview(
            title="Ручной отзыв",
            author_name="Анна",
            quote="Отличный магазин",
            sort_order=1,
            is_active=True,
        )
        manual.video.save(
            "manual.mp4",
            ContentFile(
                b"\x00\x00\x00\x18ftypisom\x00\x00\x00\x01isomavc1\x00\x00\x00\x08mdat"
            ),
            save=True,
        )

        result = import_legacy_video_reviews(public_root=self.root)
        self.assertEqual(len(result["created"]), 0)
        self.assertIn(marker, result["skipped"])

        legacy.refresh_from_db()
        manual.refresh_from_db()
        self.assertEqual(legacy.author_name, "")
        self.assertEqual(legacy.quote, "")
        self.assertEqual(manual.author_name, "Анна")
        self.assertEqual(manual.quote, "Отличный магазин")

    def test_import_gallery_idempotent(self):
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
            vr = VideoReview.objects.get()
            self.assertEqual(vr.author_name, "")
            self.assertEqual(vr.quote, "")

            pub = self.client.get("/api/v1/content/video-reviews/")
            self.assertEqual(pub.status_code, 200)
            row = next(r for r in pub.json() if str(r["id"]) == str(vr.id))
            self.assertEqual(row.get("author_name") or "", "")
            self.assertEqual(row.get("quote") or "", "")
            self.assertNotIn("Покупатель", json.dumps(row, ensure_ascii=False))
            self.assertNotIn(
                "Реальный отзыв из магазина",
                json.dumps(row, ensure_ascii=False),
            )

            g = self.client.post("/api/v1/admin/content/page-gallery/import-static/")
            self.assertEqual(g.status_code, 200, g.content)
            self.assertEqual(len(g.json()["created"]), 1)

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
