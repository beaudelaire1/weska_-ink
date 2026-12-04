"""Exporte les données de la boutique, sans aucune donnée client, dans une archive .tar.gz.

Contenu : collections, produits et visuels, stocks et leur historique, zones de livraison, codes
promo, contenus du site, FAQ, réglages de facturation et comptes de l'équipe (is_staff). Les comptes
clients, commandes, paiements, factures, sessions et journaux de connexion restent en dehors.
L'archive se recharge avec ``import_shop_data``.
"""
import io
import tarfile
from pathlib import Path

from django.apps import apps
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core import serializers
from django.core.management import BaseCommand

MODELS = [
    "catalog.Collection",
    "catalog.Product",
    "catalog.ProductImage",
    "inventory.StockItem",
    "inventory.StockMovement",
    "orders.DeliveryZone",
    "orders.PromoCode",
    "core.SiteContent",
    "core.FaqEntry",
    "billing.InvoiceSettings",
]


def shop_objects():
    yield from get_user_model().objects.filter(is_staff=True).order_by("pk")
    for label in MODELS:
        model = apps.get_model(label)
        queryset = model.objects.order_by("pk")
        if label == "inventory.StockMovement":
            queryset = queryset.filter(order__isnull=True)
        yield from queryset


class Command(BaseCommand):
    help = "Exporte catalogue, stocks, réglages et comptes de l'équipe (sans clients) dans une archive."

    def add_arguments(self, parser):
        parser.add_argument("archive", help="Chemin de l'archive à créer, par exemple weska-donnees.tar.gz.")

    def handle(self, *args, **options):
        objects = list(shop_objects())
        data = serializers.serialize("json", objects, indent=1, use_natural_foreign_keys=True).encode("utf-8")
        users = [obj for obj in objects if obj._meta.label == settings.AUTH_USER_MODEL]

        media_root = Path(settings.MEDIA_ROOT)
        files = sorted({name for obj in objects for name in _file_names(obj)})
        missing = [name for name in files if not (media_root / name).is_file()]
        with tarfile.open(options["archive"], "w:gz") as archive:
            info = tarfile.TarInfo("data.json")
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
            for name in files:
                if name not in missing:
                    archive.add(media_root / name, arcname=f"media/{name}", recursive=False)

        counts = {}
        for obj in objects:
            counts[obj._meta.verbose_name_plural] = counts.get(obj._meta.verbose_name_plural, 0) + 1
        summary = ", ".join(f"{count} {name}" for name, count in counts.items())
        self.stdout.write(self.style.SUCCESS(f"Archive {options['archive']} : {summary}, {len(files) - len(missing)} fichiers."))
        if missing:
            self.stdout.write(self.style.WARNING("Fichiers introuvables, non inclus : " + ", ".join(missing)))
        if users:
            self.stdout.write(f"Comptes de l'équipe : {', '.join(user.get_username() for user in users)}.")


def _file_names(obj):
    for field in obj._meta.fields:
        if field.get_internal_type() in {"FileField", "ImageField"}:
            value = getattr(obj, field.name)
            if value:
                yield value.name
