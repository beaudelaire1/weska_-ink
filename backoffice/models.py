from django.conf import settings
from django.db import models


class Notification(models.Model):
    class Audience(models.TextChoices):
        STAFF = "STAFF", "Équipe"
        CUSTOMER = "CUSTOMER", "Client"

    class Kind(models.TextChoices):
        ORDER_RECEIVED = "ORDER_RECEIVED", "Nouvelle commande"
        PAYMENT_CONFIRMED = "PAYMENT_CONFIRMED", "Paiement confirmé"
        ORDER_STATUS = "ORDER_STATUS", "Mise à jour de commande"
        ORDER_CANCELLED = "ORDER_CANCELLED", "Commande annulée"
        DELIVERY_UPDATED = "DELIVERY_UPDATED", "Suivi de livraison"
        INVOICE_ISSUED = "INVOICE_ISSUED", "Facture émise"
        CREDIT_NOTE_ISSUED = "CREDIT_NOTE_ISSUED", "Avoir émis"
        LOW_STOCK = "LOW_STOCK", "Stock bas"
        ORDER_REFUNDED = "ORDER_REFUNDED", "Commande remboursée"
        PAYMENT_ATTENTION = "PAYMENT_ATTENTION", "Paiement à rapprocher"
        OPERATIONS_ALERT = "OPERATIONS_ALERT", "Alerte d'exploitation"
        CONTACT_MESSAGE = "CONTACT_MESSAGE", "Message de contact"

    class EmailStatus(models.TextChoices):
        PENDING = "PENDING", "En attente"
        SENDING = "SENDING", "En cours"
        SENT = "SENT", "Envoyé"
        FAILED = "FAILED", "Échec"

    audience = models.CharField("destinataire", max_length=8, choices=Audience.choices, db_index=True)
    recipient_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="compte destinataire",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="weska_notifications",
    )
    recipient_email = models.EmailField("e-mail destinataire", blank=True)
    reply_to = models.EmailField("répondre à", blank=True)
    order = models.ForeignKey(
        "orders.Order",
        verbose_name="commande",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="notifications",
    )
    product = models.ForeignKey(
        "catalog.Product",
        verbose_name="produit concerné",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="notifications",
    )
    kind = models.CharField("type", max_length=24, choices=Kind.choices, db_index=True)
    title = models.CharField("titre", max_length=180)
    message = models.TextField("message")
    target_path = models.CharField("lien", max_length=255, blank=True)
    dedupe_key = models.CharField("clé d'événement", max_length=64, unique=True)
    created_at = models.DateTimeField("reçue le", auto_now_add=True, db_index=True)
    read_at = models.DateTimeField("lue le", null=True, blank=True)
    email_sent_at = models.DateTimeField("e-mail envoyé le", null=True, blank=True)
    email_status = models.CharField("état de l'e-mail", max_length=8, choices=EmailStatus.choices, default=EmailStatus.PENDING)
    email_last_attempt_at = models.DateTimeField("dernier essai d'e-mail", null=True, blank=True)
    email_attempts = models.PositiveSmallIntegerField("essais d'envoi", default=0)
    email_error = models.TextField("erreur d'e-mail", blank=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        indexes = [
            models.Index(fields=["recipient_user", "audience", "read_at", "created_at"]),
            models.Index(fields=["email_sent_at", "email_attempts"]),
        ]
        verbose_name = "notification"
        verbose_name_plural = "notifications"

    def __str__(self):
        return self.title
