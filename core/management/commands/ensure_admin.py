"""Garantit le compte administrateur de la boutique à chaque déploiement.

Les identifiants viennent des variables d'environnement ``WESKA_ADMIN_USERNAME``,
``WESKA_ADMIN_EMAIL`` et ``WESKA_ADMIN_PASSWORD``. Le compte est créé s'il manque, sinon il est
réactivé avec les droits complets, et son mot de passe est remis à celui de la variable s'il a
changé : la variable fait foi, c'est elle qu'il faut modifier pour changer ce mot de passe.
"""
import os

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management import BaseCommand, CommandError
from django.db import transaction

ADMIN_GROUP = "Administrateurs"


class Command(BaseCommand):
    help = "Crée ou rétablit le compte administrateur défini par WESKA_ADMIN_USERNAME / _EMAIL / _PASSWORD."

    @transaction.atomic
    def handle(self, *args, **options):
        username = os.environ.get("WESKA_ADMIN_USERNAME", "").strip()
        email = os.environ.get("WESKA_ADMIN_EMAIL", "").strip()
        password = os.environ.get("WESKA_ADMIN_PASSWORD", "")
        if not username:
            self.stdout.write("WESKA_ADMIN_USERNAME absent : aucun compte administrateur garanti.")
            return
        if not email or not password:
            raise CommandError("WESKA_ADMIN_EMAIL et WESKA_ADMIN_PASSWORD sont obligatoires avec WESKA_ADMIN_USERNAME.")

        User = get_user_model()
        user = User.objects.filter(username=username).first()
        created = user is None
        if created:
            user = User(username=username)
        try:
            validate_password(password, user)
        except ValidationError as error:
            raise CommandError("WESKA_ADMIN_PASSWORD refusé : " + " ".join(error.messages)) from error

        user.email = email
        user.is_active = user.is_staff = user.is_superuser = True
        password_changed = created or not user.check_password(password)
        if password_changed:
            user.set_password(password)
        user.save()
        group = Group.objects.filter(name=ADMIN_GROUP).first()
        if group:
            user.groups.add(group)

        if created:
            state = "créé"
        elif password_changed:
            state = "rétabli (mot de passe remis à WESKA_ADMIN_PASSWORD)"
        else:
            state = "vérifié"
        self.stdout.write(self.style.SUCCESS(f"Compte administrateur « {username} » {state}."))
