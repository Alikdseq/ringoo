from django.db import migrations, models
import django.db.models.deletion
import uuid


class Migration(migrations.Migration):

    dependencies = [
        ("orders", "0016_onec_operation_user_set_null"),
        ("payments", "0006_payment_receipt_snapshot"),
    ]

    operations = [
        migrations.AddField(
            model_name="payment",
            name="yookassa_receipt_id",
            field=models.CharField(
                blank=True,
                db_index=True,
                default="",
                max_length=64,
                verbose_name="ID первого чека ЮKassa",
            ),
        ),
        migrations.CreateModel(
            name="SettlementReceipt",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("yookassa_payment_id", models.CharField(db_index=True, max_length=64, verbose_name="payment_id ЮKassa")),
                ("onec_event_id", models.CharField(blank=True, default="", max_length=128, verbose_name="event_id 1С")),
                ("yookassa_receipt_id", models.CharField(blank=True, default="", max_length=64, verbose_name="ID второго чека")),
                ("receipt_snapshot", models.JSONField(blank=True, default=dict, verbose_name="Снимок второго чека")),
                ("amount", models.DecimalField(decimal_places=2, max_digits=12, verbose_name="Сумма зачёта")),
                ("currency", models.CharField(default="RUB", max_length=3)),
                ("idempotence_key", models.CharField(max_length=64, unique=True, verbose_name="Idempotence-Key")),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("pending", "Ожидает отправки"),
                            ("sending", "Отправляется"),
                            ("succeeded", "Зарегистрирован"),
                            ("canceled", "Регистрация отменена ЮKassa"),
                            ("failed", "Постоянная ошибка"),
                            ("ambiguous", "Результат неоднозначен"),
                        ],
                        db_index=True,
                        default="pending",
                        max_length=16,
                    ),
                ),
                ("external_status", models.CharField(blank=True, default="", max_length=16, verbose_name="Статус ЮKassa")),
                ("attempts", models.PositiveIntegerField(default=0)),
                ("sent_at", models.DateTimeField(blank=True, null=True)),
                ("registered_at", models.DateTimeField(blank=True, null=True)),
                ("next_attempt_at", models.DateTimeField(blank=True, null=True)),
                ("last_error", models.CharField(blank=True, default="", max_length=512)),
                ("error_code", models.CharField(blank=True, default="", max_length=64)),
                ("ambiguous", models.BooleanField(default=False)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "order",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="settlement_receipt",
                        to="orders.order",
                        verbose_name="Заказ",
                    ),
                ),
                (
                    "payment",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="settlement_receipt",
                        to="payments.payment",
                        verbose_name="Исходный платёж",
                    ),
                ),
            ],
            options={
                "verbose_name": "Чек зачёта предоплаты",
                "verbose_name_plural": "Чеки зачёта предоплаты",
                "db_table": "payments_settlement_receipt",
                "ordering": ["-created_at"],
            },
        ),
        migrations.AddIndex(
            model_name="settlementreceipt",
            index=models.Index(fields=["status", "next_attempt_at"], name="payments_se_status_9a1c2d_idx"),
        ),
        migrations.AddConstraint(
            model_name="settlementreceipt",
            constraint=models.UniqueConstraint(
                condition=models.Q(("yookassa_receipt_id", ""), _negated=True),
                fields=("yookassa_receipt_id",),
                name="payments_settlement_receipt_yk_id_uniq",
            ),
        ),
    ]
