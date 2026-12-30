from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("payments", "0005_block10_state_sync"),
    ]

    operations = [
        migrations.AddField(
            model_name="payment",
            name="receipt_snapshot",
            field=models.JSONField(blank=True, default=dict),
        ),
        migrations.AddField(
            model_name="payment",
            name="receipt_registration",
            field=models.CharField(
                blank=True,
                default="",
                help_text="receipt_registration из API ЮKassa: pending, succeeded или canceled",
                max_length=16,
                verbose_name="Статус регистрации чека",
            ),
        ),
    ]
