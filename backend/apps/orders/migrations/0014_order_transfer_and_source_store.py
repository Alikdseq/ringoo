from django.db import migrations, models
import django.db.models.deletion


def backfill_source_store(apps, schema_editor):
    OrderItem = apps.get_model("orders", "OrderItem")
    # Исторические позиции: резерв был в магазине заказа.
    for item in OrderItem.objects.select_related("order").iterator():
        pickup_id = getattr(item.order, "store_id", None)
        if pickup_id and item.source_store_id is None:
            item.source_store_id = pickup_id
            item.save(update_fields=["source_store_id"])


def noop_reverse(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [
        ("stores", "0001_store_and_stock"),
        ("orders", "0013_order_admin_deleted_at"),
    ]

    operations = [
        migrations.AddField(
            model_name="order",
            name="transfer_state",
            field=models.CharField(
                choices=[
                    ("none", "Перемещение не требуется"),
                    ("awaiting_arrival", "Ожидает поступления в магазин"),
                    ("arrived", "Поступление подтверждено"),
                ],
                db_index=True,
                default="none",
                help_text=(
                    "none — товар зарезервирован в магазине выдачи; "
                    "awaiting_arrival — часть/весь товар с внутреннего склада; "
                    "arrived — сотрудник подтвердил прибытие в магазин выдачи."
                ),
                max_length=32,
                verbose_name="Статус перемещения со склада",
            ),
        ),
        migrations.AddField(
            model_name="order",
            name="transfer_arrived_at",
            field=models.DateTimeField(
                blank=True,
                null=True,
                verbose_name="Подтверждение прибытия",
            ),
        ),
        migrations.AddField(
            model_name="order",
            name="ready_notified_at",
            field=models.DateTimeField(
                blank=True,
                null=True,
                verbose_name="Уведомление «готов к выдаче» отправлено",
            ),
        ),
        migrations.AddField(
            model_name="orderitem",
            name="source_store",
            field=models.ForeignKey(
                blank=True,
                help_text=(
                    "Где физически зарезервирован товар. "
                    "Может отличаться от Order.store (магазин выдачи), "
                    "например внутренний склад tech-sklad."
                ),
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="sourced_order_items",
                to="stores.store",
                verbose_name="Склад/магазин резерва",
            ),
        ),
        migrations.RunPython(backfill_source_store, noop_reverse),
    ]
