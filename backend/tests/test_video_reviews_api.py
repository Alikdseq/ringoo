"""Блок 8.3: публичный список активных видеоотзывов."""

from __future__ import annotations

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from rest_framework.test import APIClient

from apps.content.models import VideoReview


class VideoReviewApiTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.active = VideoReview.objects.create(
            author_name="Анна",
            city="Владикавказ",
            quote="Отлично",
            video=SimpleUploadedFile("a.mp4", b"fake-mp4-bytes", content_type="video/mp4"),
            sort_order=1,
            is_active=True,
        )
        VideoReview.objects.create(
            author_name="Hidden",
            city="X",
            quote="no",
            video=SimpleUploadedFile("b.mp4", b"fake-mp4-bytes", content_type="video/mp4"),
            sort_order=2,
            is_active=False,
        )

    def test_lists_only_active(self):
        resp = self.client.get("/api/v1/content/video-reviews/")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.data), 1)
        self.assertEqual(resp.data[0]["author_name"], "Анна")
        self.assertTrue(resp.data[0]["video_url"])
