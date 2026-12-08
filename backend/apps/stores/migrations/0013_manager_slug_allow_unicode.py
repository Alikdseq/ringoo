# Generated manually: allow unicode manager slugs (existing /staff/<slug>/ URLs).

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("stores", "0012_set_kosta_199_coordinates"),
    ]

    operations = [
        migrations.AlterField(
            model_name="manager",
            name="slug",
            field=models.SlugField(
                allow_unicode=True,
                max_length=255,
                unique=True,
                verbose_name="Slug",
            ),
        ),
    ]
