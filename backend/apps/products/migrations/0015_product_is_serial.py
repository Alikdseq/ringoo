from django.db import migrations, models


def backfill_is_serial_from_stock(apps, schema_editor):
    """
    Первичная классификация по текущим остаткам:
    любой Stock с непустым onec_series_id → Product.is_serial=True.
    Остальные остаются False (нет подтверждённого seriesID в БД).
    """
    Product = apps.get_model("products", "Product")
    Stock = apps.get_model("stores", "Stock")
    serial_ids = (
        Stock.objects.exclude(onec_series_id="")
        .values_list("product_id", flat=True)
        .distinct()
    )
    Product.objects.filter(pk__in=serial_ids).update(is_serial=True)


def noop_reverse(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [
        ("products", "0014_product_home_collection_flags"),
        ("stores", "0006_stock_onec_series"),
    ]

    operations = [
        migrations.AddField(
            model_name="product",
            name="is_serial",
            field=models.BooleanField(
                db_index=True,
                default=False,
                help_text=(
                    "True, если в выгрузке 1С для номенклатуры встречался seriesID. "
                    "Признак номенклатуры: не сбрасывается при нулевом остатке. "
                    "Для серийных действует наценка 20% на безнал."
                ),
                verbose_name="Серийный товар",
            ),
        ),
        migrations.RunPython(backfill_is_serial_from_stock, noop_reverse),
    ]
