from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("products", "0013_catalog_event"),
    ]

    operations = [
        migrations.AddField(
            model_name="product",
            name="show_in_popular_now",
            field=models.BooleanField(
                db_index=True,
                default=False,
                help_text="Ручной выбор для блока главной. Не участвует в обмене с 1С.",
                verbose_name="Показывать в «Популярное сейчас»",
            ),
        ),
        migrations.AddField(
            model_name="product",
            name="show_in_todays_products",
            field=models.BooleanField(
                db_index=True,
                default=False,
                help_text="Ручной выбор для блока главной. Не участвует в обмене с 1С.",
                verbose_name="Показывать в «Товары дня»",
            ),
        ),
    ]
