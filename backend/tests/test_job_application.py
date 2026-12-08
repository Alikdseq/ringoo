"""Анкета кандидата: публичная подача, идемпотентность, админ API, PDF."""

from __future__ import annotations

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from apps.crm.models import JobApplication

User = get_user_model()


@override_settings(
    CACHES={
        "default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"},
        "sessions": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"},
    },
    ADMIN_OTP_ENABLED=False,
)
class JobApplicationApiTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.payload = {
            "full_name": "Иванов Иван Иванович",
            "phone": "+79001234567",
            "email": "ivan@example.com",
            "address": "Владикавказ",
            "education": "ВУЗ, 2020",
            "last_job": "Ringoo, консультант, 2021-2023",
            "sales_experience": "2 года",
            "pc_skills": "1С, касса",
            "desired_schedule": "2/2",
            "desired_salary": "50000",
            "ready_shift_weekends": "Да",
            "available_from": "сразу",
            "vacancy_source": "сайт",
            "accuracy_confirmed": True,
            "consent_personal_data": True,
        }

    def test_create_job_application(self):
        resp = self.client.post("/api/v1/crm/job-applications/", self.payload, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        body = resp.json()
        self.assertTrue(body["application_number"].startswith("JOB-"))
        app = JobApplication.objects.get(pk=body["id"])
        self.assertEqual(app.full_name, "Иванов Иван Иванович")
        self.assertEqual(app.status, JobApplication.STATUS_NEW)
        self.assertTrue(app.accuracy_confirmed)

    def test_rejects_without_consent(self):
        bad = dict(self.payload, consent_personal_data=False)
        resp = self.client.post("/api/v1/crm/job-applications/", bad, format="json")
        self.assertEqual(resp.status_code, 400)

    def test_idempotency_key_prevents_duplicate(self):
        headers = {"HTTP_X_IDEMPOTENCY_KEY": "job-test-key-1"}
        first = self.client.post(
            "/api/v1/crm/job-applications/", self.payload, format="json", **headers
        )
        self.assertEqual(first.status_code, 201, first.content)
        second = self.client.post(
            "/api/v1/crm/job-applications/", self.payload, format="json", **headers
        )
        self.assertEqual(second.status_code, 201, second.content)
        self.assertEqual(first.json()["id"], second.json()["id"])
        self.assertEqual(JobApplication.objects.count(), 1)

    def test_different_idempotency_keys_create_separate_applications(self):
        a = self.client.post(
            "/api/v1/crm/job-applications/",
            self.payload,
            format="json",
            HTTP_X_IDEMPOTENCY_KEY="job-a",
        )
        b = self.client.post(
            "/api/v1/crm/job-applications/",
            dict(self.payload, phone="+79007654321", full_name="Петров Пётр"),
            format="json",
            HTTP_X_IDEMPOTENCY_KEY="job-b",
        )
        self.assertEqual(a.status_code, 201)
        self.assertEqual(b.status_code, 201)
        self.assertNotEqual(a.json()["id"], b.json()["id"])
        self.assertEqual(JobApplication.objects.count(), 2)

    def test_public_cannot_list_or_download(self):
        create = self.client.post("/api/v1/crm/job-applications/", self.payload, format="json")
        app_id = create.json()["id"]
        listed = self.client.get("/api/v1/admin/crm/job-applications/")
        self.assertIn(listed.status_code, (401, 403))
        detail = self.client.get(f"/api/v1/admin/crm/job-applications/{app_id}/")
        self.assertIn(detail.status_code, (401, 403))
        download = self.client.get(f"/api/v1/admin/crm/job-applications/{app_id}/download/")
        self.assertIn(download.status_code, (401, 403))
        patched = self.client.patch(
            f"/api/v1/admin/crm/job-applications/{app_id}/patch/",
            {"status": "hired"},
            format="json",
        )
        self.assertIn(patched.status_code, (401, 403))

    def test_admin_list_detail_download_pdf_and_status(self):
        create = self.client.post("/api/v1/crm/job-applications/", self.payload, format="json")
        app_id = create.json()["id"]
        admin = User.objects.create_user(
            phone="79001112233",
            password="pass",
            is_staff=True,
            is_superuser=True,
        )
        self.client.force_authenticate(user=admin)

        listed = self.client.get("/api/v1/admin/crm/job-applications/")
        self.assertEqual(listed.status_code, 200)
        self.assertEqual(listed.json()["count"], 1)

        detail = self.client.get(f"/api/v1/admin/crm/job-applications/{app_id}/")
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.json()["phone"], "+79001234567")

        patched = self.client.patch(
            f"/api/v1/admin/crm/job-applications/{app_id}/patch/",
            {"status": "in_review"},
            format="json",
        )
        self.assertEqual(patched.status_code, 200, patched.content)
        self.assertEqual(JobApplication.objects.get(pk=app_id).status, "in_review")

        download = self.client.get(
            f"/api/v1/admin/crm/job-applications/{app_id}/download/",
            {"file_format": "pdf"},
        )
        self.assertEqual(download.status_code, 200)
        self.assertEqual(download["Content-Type"], "application/pdf")
        self.assertTrue(download.content.startswith(b"%PDF"))
        self.assertIn(".pdf", download["Content-Disposition"])

        html = self.client.get(
            f"/api/v1/admin/crm/job-applications/{app_id}/download/",
            {"file_format": "html"},
        )
        self.assertEqual(html.status_code, 200)
        self.assertIn("Анкета кандидата", html.content.decode("utf-8"))

    def test_pdf_wraps_long_cyrillic_answers_across_pages(self):
        from io import BytesIO

        from pypdf import PdfReader

        long_payload = dict(
            self.payload,
            education=("Длинный текст образования. " * 60).strip(),
            last_job=("Длинный текст места работы. " * 60).strip(),
            sales_experience=("Опыт продаж. " * 80).strip(),
        )
        create = self.client.post("/api/v1/crm/job-applications/", long_payload, format="json")
        self.assertEqual(create.status_code, 201, create.content)
        app_id = create.json()["id"]
        admin = User.objects.create_user(
            phone="79009998877",
            password="pass",
            is_staff=True,
            is_superuser=True,
        )
        self.client.force_authenticate(user=admin)
        download = self.client.get(
            f"/api/v1/admin/crm/job-applications/{app_id}/download/",
            {"file_format": "pdf"},
        )
        self.assertEqual(download.status_code, 200)
        reader = PdfReader(BytesIO(download.content))
        self.assertGreaterEqual(len(reader.pages), 2)
        text = "\n".join((p.extract_text() or "") for p in reader.pages)
        self.assertIn("Анкета кандидата", text)
        self.assertIn("Иванов Иван Иванович", text)
        self.assertIn("Длинный текст образования", text)
