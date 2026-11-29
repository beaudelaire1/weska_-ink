import secrets
from types import SimpleNamespace

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.core.validators import validate_email
from django.template.loader import render_to_string
from django.utils import timezone

from backoffice.models import Notification
from backoffice.notifications import InlineSiteVisualEmail, _attach_inline_site_visuals, _email_body, _email_context, _money
from catalog.models import Product


class PreviewItems:
    def __init__(self, items):
        self.items = items

    def __iter__(self):
        return iter(self.items)

    def all(self):
        return self.items

    def select_related(self, *fields):
        return self

    def prefetch_related(self, *fields):
        return self


class Command(BaseCommand):
    help = "Envoie un aperçu client via le SMTP configuré pour vérifier le rendu des e-mails."

    def add_arguments(self, parser):
        parser.add_argument("--to", required=True, help="Adresse destinataire de l'e-mail d'aperçu.")
        parser.add_argument("--cc", help="Adresse à mettre en copie de l'e-mail d'aperçu.")
        parser.add_argument("--product-id", type=int, help="Choisir un produit précis du catalogue.")
        parser.add_argument(
            "--category",
            choices=("order_received", "stock_minimal", "order_cancelled", "payment_confirmed"),
            default="order_received",
            help="Catégorie de notification à simuler.",
        )

    def handle(self, *args, **options):
        recipient = options["to"].strip()
        try:
            validate_email(recipient)
        except Exception as error:
            raise CommandError("Saisis une adresse e-mail destinataire valide.") from error

        copy_recipient = options["cc"].strip() if options["cc"] else ""
        if copy_recipient:
            try:
                validate_email(copy_recipient)
            except Exception as error:
                raise CommandError("Saisis une adresse e-mail valide pour la copie.") from error

        if settings.EMAIL_BACKEND != "django.core.mail.backends.smtp.EmailBackend":
            raise CommandError(
                "L'envoi est arrêté : EMAIL_BACKEND doit utiliser le backend SMTP. "
                "Copie .env.example vers .env puis configure les identifiants SMTP du compte WESKA INK."
            )
        if not settings.EMAIL_HOST or not settings.EMAIL_HOST_USER or not settings.EMAIL_HOST_PASSWORD:
            raise CommandError(
                "L'envoi est arrêté : configure EMAIL_HOST, EMAIL_HOST_USER et EMAIL_HOST_PASSWORD dans .env."
            )
        if settings.EMAIL_HOST_PASSWORD == "replace-with-google-app-password":
            raise CommandError("Remplace le mot de passe d'exemple par le mot de passe d'application SMTP WESKA INK dans .env.")

        product_query = Product.objects.prefetch_related("images")
        if options["product_id"]:
            product = product_query.filter(pk=options["product_id"]).first()
            if not product:
                raise CommandError("Ce produit n'existe pas.")
        else:
            product = product_query.filter(status=Product.Status.PUBLISHED).first()
            if not product:
                raise CommandError("Aucun produit publié n'est disponible pour l'aperçu; aucun e-mail n'a été envoyé.")

        category = options["category"]
        order_number = f"WI-{timezone.localdate():%y%m%d}-{secrets.token_hex(4).upper()}"
        stock_item = getattr(product, "stock", None)
        stock_threshold = max(3, stock_item.alert_threshold if stock_item else 3)
        stock_reserved = stock_threshold
        stock_physical = stock_threshold + 1
        stock_available = stock_physical - stock_reserved
        category_data = {
            "order_received": {
                "number": order_number,
                "kind": Notification.Kind.ORDER_RECEIVED,
                "audience": Notification.Audience.CUSTOMER,
                "title": f"Commande reçue · {order_number}",
                "message": "Nous avons bien reçu votre commande. Son paiement reste à confirmer.",
                "kind_label": "Nouvelle commande",
                "order_status": "PENDING",
            },
            "stock_minimal": {
                "number": order_number,
                "kind": Notification.Kind.LOW_STOCK,
                "audience": Notification.Audience.STAFF,
                "title": f"Stock bas · {product.name}",
                "message": (
                    f"Stock bas pour {product.name} ({product.sku}). "
                    f"Stock physique : {stock_physical} ; réservé : {stock_reserved} ; "
                    f"disponible : {stock_available} ; seuil d'alerte : {stock_threshold}. "
                    f"Déclencheur : vente en caisse sur la commande {order_number}."
                ),
                "kind_label": "Alerte de stock bas",
                "order_status": "PAID",
            },
            "order_cancelled": {
                "number": order_number,
                "kind": Notification.Kind.ORDER_CANCELLED,
                "audience": Notification.Audience.CUSTOMER,
                "title": f"Commande annulée · {order_number}",
                "message": (
                    f"La commande {order_number} a été annulée par l'équipe WESKA INK. "
                    f"Motif : annulation demandée par le client. "
                    f"Articles annulés : 1 × {product.name} ({product.sku})."
                ),
                "kind_label": "Commande annulée",
                "order_status": "CANCELLED",
            },
            "payment_confirmed": {
                "number": order_number,
                "kind": Notification.Kind.PAYMENT_CONFIRMED,
                "audience": Notification.Audience.CUSTOMER,
                "title": f"Paiement confirmé · {order_number}",
                "message": (
                    f"Le paiement par carte bancaire de {_money(product.price_cents)} a été confirmé "
                    f"pour la commande {order_number}. Articles concernés : 1 × {product.name} ({product.sku})."
                ),
                "kind_label": "Paiement confirmé",
                "order_status": "PAID",
            },
        }[category]

        line_total = product.price_cents
        order_item = SimpleNamespace(
            product=product,
            product_name=product.name,
            quantity=1,
            unit_price_cents=line_total,
            line_total_cents=line_total,
        )
        order = SimpleNamespace(
            number=category_data["number"],
            status=category_data["order_status"],
            subtotal_cents=line_total,
            discount_cents=0,
            shipping_cents=0,
            total_cents=line_total,
            items=PreviewItems([order_item]),
        )
        notification = SimpleNamespace(
            kind=category_data["kind"],
            audience=category_data["audience"],
            title=category_data["title"],
            message=category_data["message"],
            get_kind_display=lambda: category_data["kind_label"],
            order_id=1,
            order=order,
            target_path="",
        )
        context = _email_context(notification)
        email = InlineSiteVisualEmail(
            subject=f"{notification.title} - [test notification automatique]",
            body=_email_body(context),
            from_email=settings.DEFAULT_FROM_EMAIL,
            to=[recipient],
            cc=[copy_recipient] if copy_recipient else [],
        )
        email.encoding = "utf-8"
        email.attach_alternative(render_to_string("emails/notification.html", context), "text/html")
        _attach_inline_site_visuals(email, context)

        try:
            sent = email.send(fail_silently=False)
        except Exception as error:
            raise CommandError(f"Échec de l'envoi via le SMTP configuré : {error}") from error
        if sent != 1:
            raise CommandError("Le serveur SMTP n'a confirmé aucun envoi.")

        copy_message = f" (copie à {copy_recipient})" if copy_recipient else ""
        self.stdout.write(self.style.SUCCESS(f"Aperçu de notification ({category}) envoyé à {recipient}{copy_message} via le SMTP configuré en UTF-8."))
