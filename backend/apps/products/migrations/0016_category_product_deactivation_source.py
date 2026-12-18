# Generated manually for daily 1C categories sync (Task 4).

from django.db import migrations, models


def backfill_manual_deactivation_source(apps, schema_editor):
    """Существующие неактивные категории и товары считаем отключёнными вручную."""
    Category = apps.get_model("products", "Category")
    Product = apps.get_model("products", "Product")
    Category.objects.filter(is_active=False, deactivation_source="").update(
        deactivation_source="manual"
    )
    Product.objects.filter(is_active=False, deactivation_source="").update(
        deactivation_source="manual"
    )


class Migration(migrations.Migration):

    dependencies = [
        ("products", "0015_product_is_serial"),
    ]

    operations = [
        migrations.AddField(
            model_name="category",
            name="deactivated_at",
            field=models.DateTimeField(blank=True, null=True, verbose_name="Дата деактивации"),
        ),
        migrations.AddField(
            model_name="category",
            name="deactivation_source",
            field=models.CharField(
                blank=True,
                choices=[
                    ("", "—"),
                    ("manual", "Вручную"),
                    ("onec_daily_categories", "Ежедневная синхронизация категорий 1С"),
                ],
                db_index=True,
                default="",
                max_length=32,
                verbose_name="Источник деактивации",
            ),
        ),
        migrations.AddField(
            model_name="product",
            name="deactivated_at",
            field=models.DateTimeField(blank=True, null=True, verbose_name="Дата деактивации"),
        ),
        migrations.AddField(
            model_name="product",
            name="deactivation_source",
            field=models.CharField(
                blank=True,
                choices=[
                    ("", "—"),
                    ("manual", "Вручную"),
                    ("onec_daily_categories", "Ежедневная синхронизация категорий 1С"),
                ],
                db_index=True,
                default="",
                max_length=32,
                verbose_name="Источник деактивации",
            ),
        ),
        migrations.AlterField(
            model_name="oneccatalogsynclog",
            name="sync_type",
            field=models.CharField(
                choices=[
                    ("catalog", "Каталог (категории/товары/остатки)"),
                    ("categories", "Ежедневная синхронизация категорий 1С"),
                    ("probe", "Проверка подключения"),
                ],
                db_index=True,
                default="catalog",
                max_length=32,
            ),
        ),
        migrations.RunPython(
            backfill_manual_deactivation_source,
            reverse_code=migrations.RunPython.noop,
        ),
    ]
