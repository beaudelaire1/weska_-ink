from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.core.validators import validate_email

from backoffice.email_previews import build_preview_email, preview_slugs, sample_order


def _address(value, label):
    value = (value or "").strip()
    try:
        validate_email(value)
    except ValidationError as error:
        raise CommandError(f"Adresse {label} invalide : {value or '(vide)'}") from error
    return value


class Command(BaseCommand):
    help = (
        "Envoie pour de vrai, via le SMTP configuré, un e-mail de la boutique tel que les clients ou "
        "l'équipe le reçoivent (mêmes gabarits que Réglages > E-mails clients), avec la commande la plus récente."
    )

    def add_arguments(self, parser):
        parser.add_argument("--to", required=True, help="Destinataire.")
        parser.add_argument("--cc", action="append", default=[], help="Copie (répétable).")
        parser.add_argument("--email", dest="slugs", action="append", choices=preview_slugs(), help="E-mail à envoyer (répétable). Par défaut : commande-recue.")
        parser.add_argument("--all", action="store_true", help="Envoie tous les e-mails de la liste.")
        parser.add_argument("--suffix", default=" [Test]", help="Texte ajouté à la fin de l'objet (défaut : « [Test] »).")

    def handle(self, *args, **options):
        to = _address(options["to"], "destinataire")
        cc = [_address(value, "en copie") for value in options["cc"]]
        if settings.EMAIL_BACKEND != "django.core.mail.backends.smtp.EmailBackend":
            raise CommandError("EMAIL_BACKEND doit être le backend SMTP pour un envoi réel.")
        if not (settings.EMAIL_HOST and settings.EMAIL_HOST_USER and settings.EMAIL_HOST_PASSWORD):
            raise CommandError("Renseigne EMAIL_HOST, EMAIL_HOST_USER et EMAIL_HOST_PASSWORD dans .env.")

        slugs = preview_slugs() if options["all"] else (options["slugs"] or ["commande-recue"])
        order = sample_order()
        sent = 0
        for slug in slugs:
            message = build_preview_email(slug, order, [to], cc, options["suffix"])
            if message is None:
                self.stderr.write(f"{slug} : ignoré, aucune commande avec articles dans la base.")
                continue
            try:
                message.send(fail_silently=False)
            except Exception as error:
                raise CommandError(f"{slug} : échec de l'envoi via {settings.EMAIL_HOST} : {error}") from error
            sent += 1
            self.stdout.write(self.style.SUCCESS(f"{slug} envoyé : « {message.subject} »"))
        self.stdout.write(f"{sent} e-mail(s) envoyé(s) à {to} depuis {settings.DEFAULT_FROM_EMAIL} via {settings.EMAIL_HOST}.")
