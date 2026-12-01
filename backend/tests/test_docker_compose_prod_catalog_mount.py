"""Prod compose: web must keep catalog public bind-mount after volumes !override."""

from pathlib import Path
from unittest import TestCase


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
