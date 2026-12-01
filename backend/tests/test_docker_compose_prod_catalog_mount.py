"""Prod compose: catalog public bind-mount + RINGOO_PUBLIC_CATALOG_ROOT for importer."""

from pathlib import Path
from unittest import TestCase

from django.test import SimpleTestCase, override_settings

from apps.content.static_site_assets import (
    _public_root,
    import_legacy_video_reviews,
    import_static_page_gallery,
)


REPO_ROOT = Path(__file__).resolve().parents[2]
PROD_COMPOSE = REPO_ROOT / "docker-compose.prod.yml"


class DockerComposeProdCatalogMountTests(TestCase):
    def test_web_volumes_include_readonly_frontend_public_mount(self):
        text = PROD_COMPOSE.read_text(encoding="utf-8")
        self.assertIn("volumes: !override", text)
        self.assertIn("./frontend/public:/ringoo_catalog_public:ro", text)
        # Existing production volumes must remain.
        self.assertIn("static_volume:/app/staticfiles", text)
        self.assertIn("media_volume:/app/media", text)
        self.assertIn("logs_volume:/app/logs", text)

    def test_web_environment_sets_public_catalog_root_to_mount(self):
        text = PROD_COMPOSE.read_text(encoding="utf-8")
        self.assertIn("RINGOO_PUBLIC_CATALOG_ROOT: /ringoo_catalog_public", text)


class PublicCatalogRootImporterPathTests(SimpleTestCase):
    """Admin/CLI import (без явного public_root) должен смотреть в prod mount path."""

    @override_settings(RINGOO_PUBLIC_CATALOG_ROOT="/ringoo_catalog_public")
    def test_public_root_matches_prod_mount(self):
        self.assertEqual(_public_root(), Path("/ringoo_catalog_public"))

    @override_settings(RINGOO_PUBLIC_CATALOG_ROOT="/ringoo_catalog_public")
    def test_importer_looks_for_otzivi_and_magazins_under_prod_mount(self):
        otzivi = Path("/ringoo_catalog_public") / "otzivi"
        magazins = Path("/ringoo_catalog_public") / "magazins"

        video = import_legacy_video_reviews()
        gallery = import_static_page_gallery()

        # Без bind-mount на хосте каталоги отсутствуют — важно, что путь именно prod mount.
        self.assertEqual(video["created"], [])
        self.assertEqual(gallery["created"], [])
        self.assertTrue(
            any(str(otzivi) in err or err.endswith(str(otzivi)) for err in video["errors"]),
            video["errors"],
        )
        self.assertTrue(
            any(str(magazins) in err or err.endswith(str(magazins)) for err in gallery["errors"]),
            gallery["errors"],
        )
