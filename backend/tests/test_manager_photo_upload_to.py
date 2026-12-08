"""Имена файлов фото менеджеров — только ASCII (без кириллицы в path)."""

from django.test import SimpleTestCase

from apps.stores.models import manager_photo_upload_to


class ManagerPhotoUploadToTests(SimpleTestCase):
    def test_cyrillic_filename_becomes_ascii_uuid(self):
        path = manager_photo_upload_to(None, "Багаев_Артур.jpeg")
        self.assertTrue(path.startswith("managers/"))
        self.assertTrue(path.endswith(".jpeg"))
        name = path.rsplit("/", 1)[-1]
        self.assertTrue(name.replace(".jpeg", "").isalnum())
        self.assertNotIn("Багаев", path)
        self.assertNotIn("%", path)

    def test_unknown_extension_falls_back_to_jpg(self):
        path = manager_photo_upload_to(None, "photo.bin")
        self.assertTrue(path.endswith(".jpg"))
