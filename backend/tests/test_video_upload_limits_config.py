"""Согласованность лимитов upload: body > max video."""

from django.conf import settings
from django.test import SimpleTestCase

from apps.content.models import VideoReview


class VideoUploadLimitsConfigTests(SimpleTestCase):
    def test_data_upload_max_allows_multipart_overhead(self):
        self.assertGreater(
            settings.DATA_UPLOAD_MAX_MEMORY_SIZE,
            VideoReview.MAX_VIDEO_BYTES,
        )
        self.assertEqual(VideoReview.MAX_VIDEO_BYTES, 10 * 1024 * 1024)
