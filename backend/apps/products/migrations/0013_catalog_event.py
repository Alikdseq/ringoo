# Generated manually for block 11 analytics.

import django.db.models.deletion
import uuid
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("orders", "0013_order_admin_deleted_at"),
        ("products", "0012_category_catalog_main_flags"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="CatalogEvent",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4, editable=False, primary_key=True, serialize=False
                    ),
                ),
                (
                    "event_type",
                    models.CharField(
                        choices=[
                            ("view", "Просмотр"),
                            ("click", "Клик"),
                            ("card", "Переход в карточку"),
                            ("cart_add", "В корзину"),
                            ("order", "Заказ"),
                            ("purchase", "Покупка"),
                        ],
                        db_index=True,
                        max_length=16,
                    ),
                ),
                (
                    "session_key",
                    models.CharField(blank=True, db_index=True, default="", max_length=64),
                ),
                (
                    "dedupe_key",
                    models.CharField(blank=True, db_index=True, default="", max_length=160),
                ),
                ("metadata", models.JSONField(blank=True, default=dict)),
                (
                    "created_at",
                    models.DateTimeField(auto_now_add=True, db_index=True, verbose_name="Создано"),
                ),
                (
                    "order",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="catalog_events",
                        to="orders.order",
                        verbose_name="Заказ",
                    ),
                ),
                (
                    "product",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="catalog_events",
                        to="products.product",
                        verbose_name="Товар",
                    ),
                ),
                (
                    "user",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="catalog_events",
                        to=settings.AUTH_USER_MODEL,
                        verbose_name="Пользователь",
                    ),
                ),
            ],
            options={
                "verbose_name": "Событие каталога",
                "verbose_name_plural": "События каталога",
                "db_table": "products_catalogevent",
            },
        ),
        migrations.AddIndex(
            model_name="catalogevent",
            index=models.Index(fields=["event_type", "created_at"], name="products_ca_event_t_375e60_idx"),
        ),
        migrations.AddIndex(
            model_name="catalogevent",
            index=models.Index(
                fields=["product", "event_type", "created_at"],
                name="products_ca_product_4dc660_idx",
            ),
        ),
        migrations.AddConstraint(
            model_name="catalogevent",
            constraint=models.UniqueConstraint(
                condition=models.Q(("dedupe_key", ""), _negated=True),
                fields=("dedupe_key",),
                name="products_catalogevent_dedupe_uniq",
            ),
        ),
    ]
