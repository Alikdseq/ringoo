"""Блок 8.3: валидация размера/типа VideoReview."""

from __future__ import annotations

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase

from apps.content.models import VideoReview


class VideoReviewValidationTests(TestCase):
    def test_rejects_bad_extension(self):
        vr = VideoReview(
            author_name="X",
            video=SimpleUploadedFile("evil.exe", b"MZ", content_type="application/octet-stream"),
        )
        with self.assertRaises(ValidationError) as ctx:
            vr.full_clean()
        self.assertIn("video", ctx.exception.message_dict)

    def test_rejects_oversize(self):
        big = b"0" * (VideoReview.MAX_VIDEO_BYTES + 1)
        vr = VideoReview(
            author_name="X",
            video=SimpleUploadedFile("big.mp4", big, content_type="video/mp4"),
        )
        with self.assertRaises(ValidationError) as ctx:
            vr.full_clean()
        self.assertIn("video", ctx.exception.message_dict)

    def test_accepts_small_mp4(self):
        vr = VideoReview(
            author_name="Анна",
            city="Владикавказ",
            quote="ok",
            video=SimpleUploadedFile("ok.mp4", b"fake-mp4", content_type="video/mp4"),
        )
        vr.full_clean()
        vr.save()
        self.assertTrue(VideoReview.objects.filter(pk=vr.pk).exists())
        # cleanup file
        name = vr.video.name
        storage = vr.video.storage
        vr.delete()
        if name:
            storage.delete(name)
