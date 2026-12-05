"""Recharge une archive créée par ``export_shop_data`` dans une boutique sans catalogue.

Tout se fait dans une transaction : si une ligne échoue, rien n'est enregistré. Les visuels sont
copiés dans MEDIA_ROOT (seuls les fichiers ordinaires sous ``media/`` sont acceptés). Les comptes
de l'équipe sont rattachés par identifiant : un compte déjà présent est mis à jour. Le compte
administrateur garanti (``ensure_admin``) est rétabli à la fin.
"""
import json
import tarfile
from pathlib import Path, PurePosixPath

from django.apps import apps
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core import serializers
from django.core.management import BaseCommand, CommandError, call_command
from django.core.management.color import no_style
from django.db import connection, transaction

from catalog.models import Collection, Product
from core.management.commands.export_shop_data import MODELS


class Command(BaseCommand):
    help = "Importe une archive export_shop_data (catalogue, stocks, réglages, équipe) dans une boutique vide."

    def add_arguments(self, parser):
        parser.add_argument("archive", help="Archive .tar.gz créée par export_shop_data.")

    def handle(self, *args, **options):
        if Product.objects.exists() or Collection.objects.exists():
            raise CommandError("La boutique contient déjà des produits : import refusé pour ne rien écraser.")
        with tarfile.open(options["archive"], "r:gz") as archive:
            members = {member.name: member for member in archive.getmembers()}
            if "data.json" not in members:
                raise CommandError("Archive invalide : data.json manquant.")
            payload = json.loads(archive.extractfile(members["data.json"]).read().decode("utf-8"))
            media = [member for name, member in members.items() if name.startswith("media/")]
            for member in media:
                if not member.isfile() or ".." in PurePosixPath(member.name).parts:
                    raise CommandError(f"Fichier refusé dans l'archive : {member.name}")

            user_label = settings.AUTH_USER_MODEL.lower()
            User = get_user_model()
            with transaction.atomic():
                for entry in payload:
                    if entry["model"] == user_label:
                        existing = User.objects.filter(username=entry["fields"]["username"]).first()
                        entry["pk"] = existing.pk if existing else None
                objects = list(serializers.deserialize("json", json.dumps(payload), handle_forward_references=True))
                for wrapped in objects:
                    wrapped.save()
                for wrapped in objects:
                    if wrapped.deferred_fields:
                        wrapped.save_deferred_fields()
                self._reset_sequences()

            media_root = Path(settings.MEDIA_ROOT)
            for member in media:
                target = media_root / PurePosixPath(member.name).relative_to("media")
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.extractfile(member) as source:
                    target.write_bytes(source.read())

        call_command("ensure_admin", stdout=self.stdout)
        self.stdout.write(self.style.SUCCESS(f"Import terminé : {len(objects)} éléments, {len(media)} fichiers."))

    def _reset_sequences(self):
        models = [apps.get_model(label) for label in [*MODELS, settings.AUTH_USER_MODEL]]
        with connection.cursor() as cursor:
            for sql in connection.ops.sequence_reset_sql(no_style(), models):
                cursor.execute(sql)
