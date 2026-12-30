from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("orders", "0016_onec_operation_user_set_null"),
    ]

    operations = [
        migrations.CreateModel(
            name="OrderNumberCounter",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                (
                    "date",
                    models.CharField(max_length=8, unique=True, verbose_name="Дата YYYYMMDD"),
                ),
                (
                    "last_value",
                    models.PositiveIntegerField(default=0, verbose_name="Последний номер"),
                ),
            ],
            options={
                "verbose_name": "Счётчик номеров заказов",
                "verbose_name_plural": "Счётчики номеров заказов",
                "db_table": "orders_ordernumbercounter",
            },
        ),
    ]
