"""Demo catalogue for testing: 12 products with visuals, descriptions, stock and every status.

The data lives in ``catalog/demo/products.json`` and the visuals in ``catalog/demo/images``
(three per product: the flash on paper, a preview on skin and a dark sheet). Running the command
again updates the same references without duplicating anything. Prices and stock are examples.
"""
import json
from decimal import Decimal
from pathlib import Path

from django.core.files import File
from django.core.management import BaseCommand, call_command
from django.db import transaction
from django.utils.text import slugify

from catalog.models import Collection, Product, ProductImage
from inventory.models import StockItem, StockMovement
from inventory.services import adjust_stock

DEMO_DIR = Path(__file__).resolve().parents[2] / "demo"
GALLERY = [("peau", "Aperçu sur la peau"), ("planche", "Planche du motif")]


def _unique_slug(model, name, instance=None):
    base, candidate, suffix = slugify(name), slugify(name), 2
    while model.objects.filter(slug=candidate).exclude(pk=getattr(instance, "pk", None)).exists():
        candidate, suffix = f"{base}-{suffix}", suffix + 1
    return candidate


def _attach(field, motif, style):
    path = DEMO_DIR / "images" / f"{motif}-{style}.webp"
    with path.open("rb") as handle:
        field.save(f"{slugify(motif)}-{style}.webp", File(handle), save=False)


class Command(BaseCommand):
    help = "Crée ou met à jour le catalogue de démonstration : 12 produits avec visuels, fiches complètes et stocks."

    def add_arguments(self, parser):
        parser.add_argument("--images", action="store_true", help="Remplace aussi les visuels des produits de démonstration déjà présents.")

    @transaction.atomic
    def handle(self, *args, **options):
        call_command("setup_roles", verbosity=0)
        data = json.loads((DEMO_DIR / "products.json").read_text(encoding="utf-8"))
        motif_of = {product["name"]: product["motif"] for product in data["products"]}
        collections = {}
        for order, entry in enumerate(data["collections"]):
            collection = Collection.objects.filter(name=entry["name"]).first() or Collection(name=entry["name"], slug=_unique_slug(Collection, entry["name"]))
            collection.description, collection.display_order, collection.is_active = entry["description"], order, True
            if not collection.cover or options["images"]:
                _attach(collection.cover, entry["cover"], "flash")
            collection.save()
            collections[entry["name"]] = collection

        created = 0
        for entry in data["products"]:
            product = Product.objects.filter(sku=entry["sku"]).first()
            if product is None:
                product, created = Product(sku=entry["sku"], slug=_unique_slug(Product, entry["name"])), created + 1
            product.name = entry["name"]
            product.collection = collections[entry["collection"]]
            product.short_description, product.description = entry["short"], entry["description"]
            product.price, product.cost = Decimal(entry["price"]), Decimal(entry["cost"])
            product.dimensions, product.wear_duration = entry["dimensions"], data["wear_duration"]
            product.application_instructions, product.precautions = data["application_instructions"], data["precautions"]
            product.status, product.is_featured = entry["status"], entry["featured"]
            replace = options["images"] or not product.image
            if replace:
                _attach(product.image, entry["motif"], "flash")
            product.full_clean()
            product.save()
            if replace:
                for old in product.images.all():
                    old.image.delete(save=False)
                    old.delete()
                for order, (style, alt) in enumerate(GALLERY, start=1):
                    photo = ProductImage(product=product, alt_text=f"{product.name} : {alt.lower()}", display_order=order)
                    _attach(photo.image, motif_of[product.name], style)
                    photo.save()

            stock, _ = StockItem.objects.get_or_create(product=product)
            if stock.alert_threshold != entry["threshold"]:
                stock.alert_threshold = entry["threshold"]
                stock.save(update_fields=["alert_threshold", "updated_at"])
            delta = entry["stock"] - stock.quantity_on_hand
            if delta and stock.quantity_on_hand + delta >= stock.quantity_reserved:
                kind = StockMovement.Type.RECEIPT if stock.quantity_on_hand == 0 and delta > 0 else StockMovement.Type.ADJUSTMENT
                adjust_stock(product, delta, kind, "Catalogue de démonstration", actor=None)

        total = len(data["products"])
        self.stdout.write(self.style.SUCCESS(f"Catalogue de démonstration prêt : {total} produits ({created} créés, {total - created} mis à jour), 3 collections, {total * 3} visuels."))
