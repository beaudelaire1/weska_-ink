"""Create (or reset) a ready-to-use customer account for testing the shop and the customer area."""
import secrets

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.urls import reverse

from customer_portal.forms import CustomerSignupForm
from orders.models import Customer

DEFAULT_EMAIL = "client.test@example.com"


class Command(BaseCommand):
    help = "Crée un compte client de test déjà confirmé (ou réinitialise son mot de passe s'il existe)."

    def add_arguments(self, parser):
        parser.add_argument("--email", default=DEFAULT_EMAIL, help=f"Adresse de connexion (défaut : {DEFAULT_EMAIL}).")
        parser.add_argument("--name", default="Client Test", help="Nom affiché du client.")
        parser.add_argument("--password", help="Mot de passe ; généré au hasard si absent.")
        parser.add_argument("--allow-production", action="store_true", help="Autorise la commande quand DEBUG est désactivé.")

    def handle(self, *args, email, name, password, allow_production, **options):
        if not settings.DEBUG and not allow_production:
            raise CommandError("DEBUG est désactivé : ajoute --allow-production si tu veux vraiment un compte de test sur ce serveur.")
        email = email.strip().lower()
        password = password or secrets.token_urlsafe(12)
        User = get_user_model()
        with transaction.atomic():
            user = User.objects.filter(email__iexact=email).first()
            if user and (user.is_staff or user.is_superuser):
                raise CommandError("Cette adresse appartient à un compte de l'équipe ; choisis une autre adresse.")
            created = user is None
            if created:
                user = User(username=CustomerSignupForm.username_for(email), email=email, first_name=name[:150])
            try:
                validate_password(password, user)
            except ValidationError as exc:
                raise CommandError(" ".join(exc.messages)) from exc
            user.set_password(password)
            user.is_active = True  # email already considered confirmed
            user.save()
            customer = Customer.objects.filter(user=user).first() or Customer.objects.filter(email__iexact=email, user__isnull=True).first()
            if customer is None:
                customer = Customer(full_name=name, email=email)
            customer.user = user
            customer.save()
        self.stdout.write(self.style.SUCCESS(f"Compte client {'créé' if created else 'réinitialisé'}."))
        self.stdout.write(f"E-mail : {email}")
        self.stdout.write(f"Mot de passe : {password}")
        self.stdout.write(f"Connexion : {reverse('customer_portal:login')}")
