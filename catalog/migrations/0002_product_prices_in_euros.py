from decimal import Decimal

from django.db import migrations, models
import django.core.validators


def _convert_field(apps, field, divisor):
    Product = apps.get_model("catalog", "Product")
    for product in Product.objects.all().iterator():
        value = getattr(product, field)
        if value is not None:
            setattr(product, field, Decimal(value) / Decimal(divisor))
            product.save(update_fields=[field])


def price_to_euros(apps, schema_editor):
    _convert_field(apps, "price", "100")


def price_to_cents(apps, schema_editor):
    _convert_field(apps, "price", "0.01")


def cost_to_euros(apps, schema_editor):
    _convert_field(apps, "cost", "100")


def cost_to_cents(apps, schema_editor):
    _convert_field(apps, "cost", "0.01")


class Migration(migrations.Migration):
    dependencies = [("catalog", "0001_initial")]

    operations = [
        migrations.RenameField(model_name="product", old_name="price_cents", new_name="price"),
        migrations.AlterField(
            model_name="product",
            name="price",
            field=models.DecimalField(
                decimal_places=2,
                max_digits=9,
                validators=[django.core.validators.MinValueValidator(0.01)],
                verbose_name="prix TTC (€)",
            ),
        ),
        migrations.RunPython(price_to_euros, price_to_cents),
        migrations.RenameField(model_name="product", old_name="cost_cents", new_name="cost"),
        migrations.AlterField(
            model_name="product",
            name="cost",
            field=models.DecimalField(
                blank=True,
                decimal_places=2,
                max_digits=9,
                null=True,
                validators=[django.core.validators.MinValueValidator(0)],
                verbose_name="coût d'achat (€)",
            ),
        ),
        migrations.RunPython(cost_to_euros, cost_to_cents),
    ]
