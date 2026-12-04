import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("stores", "0001_store_and_stock"),
        ("returns", "0001_returns_and_color_mapping"),
    ]

    operations = [
        migrations.AddField(
            model_name="returnitem",
            name="restock_store",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="return_restocks",
                to="stores.store",
                verbose_name="Склад возврата на остаток",
            ),
        ),
    ]
