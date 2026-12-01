from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("orders", "0012_order_status_v2_and_inbound"),
    ]

    operations = [
        migrations.AddField(
            model_name="order",
            name="admin_deleted_at",
            field=models.DateTimeField(
                blank=True,
                db_index=True,
                help_text=(
                    "Soft-delete: заказ скрыт из админ-списка без физического удаления "
                    "и без каскада платежей/возвратов."
                ),
                null=True,
                verbose_name="Скрыт в админке",
            ),
        ),
    ]
