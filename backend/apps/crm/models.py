"""
Модели CRM: заявки на отсутствующий товар и анкеты кандидатов.
"""

import uuid

from django.conf import settings
from django.db import models
from django.utils import timezone


class MissingProductRequest(models.Model):
    """Заявка на отсутствующий товар (отправка в CRM)."""

    STATUS_NEW = "new"
    STATUS_PROCESSED = "processed"
    STATUS_CLOSED = "closed"
    STATUS_CHOICES = [
        (STATUS_NEW, "Новая"),
        (STATUS_PROCESSED, "В работе"),
        (STATUS_CLOSED, "Закрыта"),
    ]

    id = models.UUIDField(
        primary_key=True,
        default=uuid.uuid4,
        editable=False,
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="missing_product_requests",
        verbose_name="Пользователь",
    )
    product_name = models.CharField(max_length=255, verbose_name="Название товара")
    contact_name = models.CharField(max_length=255, blank=True, default="", verbose_name="Имя")
    contact_phone = models.CharField(max_length=50, verbose_name="Телефон")
    contact_email = models.EmailField(
        blank=True,
        null=True,
        verbose_name="Email",
    )
    comment = models.TextField(blank=True, null=True, verbose_name="Комментарий")
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default=STATUS_NEW,
        verbose_name="Статус",
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Дата создания")

    class Meta:
        db_table = "crm_missingproductrequest"
        verbose_name = "Заявка на отсутствующий товар"
        verbose_name_plural = "Заявки на отсутствующий товар"
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.product_name} — {self.get_status_display()}"


def _job_application_number() -> str:
    stamp = timezone.localtime().strftime("%Y%m%d")
    suffix = uuid.uuid4().hex[:6].upper()
    return f"JOB-{stamp}-{suffix}"


class JobApplication(models.Model):
    """Анкета кандидата (продавец-консультант) — поля по «Анкета_кандидата_Ринго.pdf»."""

    STATUS_NEW = "new"
    STATUS_IN_REVIEW = "in_review"
    STATUS_HIRED = "hired"
    STATUS_REJECTED = "rejected"
    STATUS_CLOSED = "closed"
    STATUS_CHOICES = [
        (STATUS_NEW, "Новая"),
        (STATUS_IN_REVIEW, "На рассмотрении"),
        (STATUS_HIRED, "Принят"),
        (STATUS_REJECTED, "Отказ"),
        (STATUS_CLOSED, "Закрыта"),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    application_number = models.CharField(
        max_length=32,
        unique=True,
        default=_job_application_number,
        verbose_name="Номер заявки",
    )
    position = models.CharField(
        max_length=128,
        default="продавец-консультант",
        verbose_name="Должность",
    )
    full_name = models.CharField(max_length=255, verbose_name="ФИО полностью")
    birth_date = models.DateField(null=True, blank=True, verbose_name="Дата рождения")
    phone = models.CharField(max_length=50, verbose_name="Телефон")
    email = models.EmailField(blank=True, default="", verbose_name="E-mail")
    address = models.CharField(max_length=500, blank=True, default="", verbose_name="Адрес проживания")
    education = models.TextField(
        blank=True,
        default="",
        verbose_name="Образование (учебное заведение, год окончания)",
    )
    last_job = models.TextField(
        blank=True,
        default="",
        verbose_name="Последнее место работы (организация, должность, период)",
    )
    sales_experience = models.TextField(
        blank=True,
        default="",
        verbose_name="Опыт в продажах / сотовой связи",
    )
    pc_skills = models.TextField(
        blank=True,
        default="",
        verbose_name="Владение ПК, кассовыми программами, CRM",
    )
    desired_schedule = models.CharField(
        max_length=255,
        blank=True,
        default="",
        verbose_name="Желаемый график работы",
    )
    desired_salary = models.CharField(
        max_length=128,
        blank=True,
        default="",
        verbose_name="Желаемый уровень дохода",
    )
    ready_shift_weekends = models.CharField(
        max_length=255,
        blank=True,
        default="",
        verbose_name="Готовность к сменному графику и работе в выходные",
    )
    available_from = models.CharField(
        max_length=128,
        blank=True,
        default="",
        verbose_name="Возможная дата выхода на работу",
    )
    vacancy_source = models.CharField(
        max_length=255,
        blank=True,
        default="",
        verbose_name="Откуда узнали о вакансии",
    )
    accuracy_confirmed = models.BooleanField(
        default=False,
        verbose_name="Достоверность указанных сведений подтверждаю",
    )
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default=STATUS_NEW,
        db_index=True,
        verbose_name="Статус",
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True, verbose_name="Дата подачи")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Обновлено")

    class Meta:
        db_table = "crm_jobapplication"
        verbose_name = "Заявка на работу"
        verbose_name_plural = "Заявки на работу"
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.application_number} — {self.full_name}"

    def save(self, *args, **kwargs):
        if not self.application_number:
            self.application_number = _job_application_number()
        super().save(*args, **kwargs)
