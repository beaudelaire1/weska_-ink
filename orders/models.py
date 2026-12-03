import secrets

from django.conf import settings
from django.db import models
from django.db.models.functions import Lower
from django.utils import timezone


class Customer(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, verbose_name="compte client", on_delete=models.SET_NULL, null=True, blank=True, related_name="customer_profiles")
    full_name = models.CharField("nom complet", max_length=160)
    email = models.EmailField("adresse e-mail", blank=True, db_index=True)
    phone = models.CharField("téléphone", max_length=40, blank=True)
    created_at = models.DateTimeField("créé le", auto_now_add=True)
    # Preferences chosen in the customer area.
    preferred_fulfillment = models.CharField("mode de remise préféré", max_length=12, blank=True, choices=[("PICKUP", "Retrait"), ("DELIVERY", "Livraison")])
    marketing_opt_in = models.BooleanField("accepte les nouveautés par e-mail", default=False)
    marketing_opt_in_at = models.DateTimeField("consentement aux nouveautés le", null=True, blank=True)

    class Meta:
        ordering = ["full_name"]
        verbose_name = "client"
        verbose_name_plural = "clients"
        constraints = [
            # One guest profile per address. Account-linked profiles are excluded on purpose:
            # an unverified sign-up keeps a provisional profile until verification merges it
            # with the guest profile (see customer_portal.views.verify_email).
            models.UniqueConstraint(
                Lower("email"),
                condition=models.Q(user__isnull=True) & ~models.Q(email=""),
                name="orders_customer_guest_email_ci_uniq",
                violation_error_message="Une fiche client invité existe déjà avec cette adresse e-mail.",
            ),
        ]

    def __str__(self):
        return f"{self.full_name} · {self.email}"


class DeliveryZone(models.Model):
    name = models.CharField("zone", max_length=100, unique=True)
    communes = models.CharField("communes desservies", max_length=240, help_text="Ex. Cayenne, Matoury, Rémire-Montjoly")
    fee_cents = models.PositiveIntegerField("frais de livraison (centimes)", default=0)
    is_active = models.BooleanField("active", default=True)
    display_order = models.PositiveSmallIntegerField("ordre", default=0)

    class Meta:
        ordering = ["display_order", "name"]
        verbose_name = "zone de livraison"
        verbose_name_plural = "zones de livraison"

    def __str__(self):
        fee = f"{self.fee_cents / 100:.2f} €".replace(".", ",")
        return f"{self.name} · {self.communes} · {fee}"


class CustomerAddress(models.Model):
    """Delivery address saved in the customer area and offered at checkout."""

    MAX_PER_CUSTOMER = 8

    customer = models.ForeignKey(Customer, verbose_name="client", on_delete=models.CASCADE, related_name="addresses")
    label = models.CharField("nom de l'adresse", max_length=60, help_text="Ex. Maison, Travail")
    recipient_name = models.CharField("destinataire", max_length=160)
    phone = models.CharField("téléphone", max_length=40, blank=True)
    address = models.CharField("adresse", max_length=200)
    postal_code = models.CharField("code postal", max_length=20)
    city = models.CharField("commune", max_length=100)
    delivery_zone = models.ForeignKey(DeliveryZone, verbose_name="zone de livraison", on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    is_default = models.BooleanField("adresse par défaut", default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-is_default", "label", "pk"]
        verbose_name = "adresse client"
        verbose_name_plural = "adresses client"
        constraints = [
            models.UniqueConstraint(fields=["customer"], condition=models.Q(is_default=True), name="orders_address_one_default_per_customer"),
        ]

    def __str__(self):
        return f"{self.label} · {self.city}"


class PromoCode(models.Model):
    """Discount code typed by the customer at checkout. The amount is computed on the item subtotal."""

    class Kind(models.TextChoices):
        PERCENT = "PERCENT", "Pourcentage"
        FIXED = "FIXED", "Montant fixe"

    code = models.CharField("code", max_length=32, unique=True, help_text="Lettres et chiffres, sans espace. Ex. BIENVENUE10")
    description = models.CharField("note interne", max_length=160, blank=True)
    kind = models.CharField("type de réduction", max_length=8, choices=Kind.choices, default=Kind.PERCENT)
    value = models.PositiveIntegerField("valeur", help_text="Pourcentage (1 à 100) ou montant en centimes.")
    minimum_subtotal_cents = models.PositiveIntegerField("montant minimum d'articles (centimes)", default=0)
    starts_at = models.DateTimeField("début", null=True, blank=True)
    ends_at = models.DateTimeField("fin", null=True, blank=True)
    max_uses = models.PositiveIntegerField("nombre d'utilisations maximum", null=True, blank=True)
    is_active = models.BooleanField("actif", default=True)
    created_at = models.DateTimeField("créé le", auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "code promo"
        verbose_name_plural = "codes promo"
        constraints = [
            models.CheckConstraint(
                condition=~models.Q(kind="PERCENT") | models.Q(value__gte=1, value__lte=100),
                name="promo_percent_between_1_and_100",
            ),
        ]

    def __str__(self):
        return self.code

    def save(self, *args, **kwargs):
        self.code = (self.code or "").strip().upper()
        super().save(*args, **kwargs)

    @property
    def label(self):
        if self.kind == self.Kind.PERCENT:
            return f"−{self.value} %"
        euros = f"{self.value / 100:.2f}".replace(".", ",")
        return f"−{euros} €"

    def use_count(self):
        """Orders that still hold the code: pending or paid, not cancelled nor refunded."""
        return self.orders.exclude(status__in=[Order.Status.CANCELLED, Order.Status.REFUNDED]).count()

    def state(self, now=None):
        now = now or timezone.now()
        if not self.is_active:
            return "inactive"
        if self.starts_at and now < self.starts_at:
            return "scheduled"
        if self.ends_at and now > self.ends_at:
            return "expired"
        if self.max_uses is not None and self.use_count() >= self.max_uses:
            return "exhausted"
        return "active"

    def discount_for(self, subtotal_cents):
        if self.kind == self.Kind.PERCENT:
            return min(subtotal_cents, subtotal_cents * self.value // 100)
        return min(subtotal_cents, self.value)

    def check_usable(self, subtotal_cents, now=None):
        """Raise ``ValidationError`` with a message for the customer when the code cannot be used."""
        from django.core.exceptions import ValidationError

        state = self.state(now)
        if state != "active":
            raise ValidationError("Ce code promo n'est pas valable en ce moment.")
        if subtotal_cents < self.minimum_subtotal_cents:
            minimum = f"{self.minimum_subtotal_cents / 100:.2f}".replace(".", ",")
            raise ValidationError(f"Ce code est valable dès {minimum} € d'articles.")


class Order(models.Model):
    class Channel(models.TextChoices):
        WEB = "WEB", "Boutique en ligne"
        POS = "POS", "Vente physique"

    class Status(models.TextChoices):
        PENDING = "PENDING", "En attente de paiement"
        PAID = "PAID", "Payée"
        PROCESSING = "PROCESSING", "En préparation"
        READY = "READY", "Prête à remettre"
        COMPLETED = "COMPLETED", "Terminée"
        CANCELLED = "CANCELLED", "Annulée"
        REFUNDED = "REFUNDED", "Remboursée"

    class Fulfillment(models.TextChoices):
        PICKUP = "PICKUP", "Retrait"
        DELIVERY = "DELIVERY", "Livraison"

    # Paid and still to be prepared by the team (sidebar counter, preparation queue).
    PREPARATION_STATUSES = (Status.PAID, Status.PROCESSING)
    # Money actually collected: counted in revenue and statistics.
    PAID_STATUSES = (Status.PAID, Status.PROCESSING, Status.READY, Status.COMPLETED)

    number = models.CharField("numéro", max_length=32, unique=True, db_index=True, blank=True)
    customer = models.ForeignKey(Customer, verbose_name="client", on_delete=models.PROTECT, related_name="orders", null=True, blank=True)
    channel = models.CharField("canal", max_length=8, choices=Channel.choices, db_index=True)
    status = models.CharField("statut", max_length=12, choices=Status.choices, default=Status.PENDING, db_index=True)
    fulfillment = models.CharField("remise", max_length=10, choices=Fulfillment.choices, default=Fulfillment.PICKUP)
    delivery_zone = models.ForeignKey(DeliveryZone, verbose_name="zone de livraison", on_delete=models.SET_NULL, null=True, blank=True)
    delivery_zone_name = models.CharField("zone enregistrée", max_length=100, blank=True)
    shipping_address = models.CharField("adresse", max_length=200, blank=True)
    shipping_postal_code = models.CharField("code postal", max_length=20, blank=True)
    shipping_city = models.CharField("commune", max_length=100, blank=True)
    subtotal_cents = models.PositiveIntegerField("sous-total", default=0)
    shipping_cents = models.PositiveIntegerField("frais de remise", default=0)
    discount_cents = models.PositiveIntegerField("réduction", default=0)
    promo_code = models.ForeignKey(PromoCode, verbose_name="code promo", on_delete=models.SET_NULL, null=True, blank=True, related_name="orders")
    promo_code_label = models.CharField("code promo utilisé", max_length=32, blank=True)
    total_cents = models.PositiveIntegerField("total", default=0)
    payment_method = models.CharField("moyen de paiement", max_length=24, blank=True)
    tracking_reference = models.CharField("référence de suivi", max_length=120, blank=True)
    notes = models.TextField("notes internes", blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, verbose_name="créée par", on_delete=models.SET_NULL, null=True, blank=True, related_name="weska_orders")
    created_at = models.DateTimeField("créée le", default=timezone.now, db_index=True)
    updated_at = models.DateTimeField("modifiée le", auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "commande"
        verbose_name_plural = "commandes"
        indexes = [models.Index(fields=["channel", "status", "created_at"])]

    def __str__(self):
        return f"{self.number} · {self.get_status_display()}"

    def save(self, *args, **kwargs):
        if not self.number:
            self.number = f"WI-{timezone.localdate():%y%m%d}-{secrets.token_hex(8).upper()}"
        super().save(*args, **kwargs)

    @property
    def payment_method_label(self):
        labels = {"CASH": "Espèces", "CARD": "Carte bancaire", "TRANSFER": "Virement", "OTHER": "Autre"}
        return labels.get(self.payment_method, self.payment_method)


class OrderItem(models.Model):
    order = models.ForeignKey(Order, verbose_name="commande", on_delete=models.CASCADE, related_name="items")
    product = models.ForeignKey("catalog.Product", verbose_name="produit", on_delete=models.SET_NULL, null=True, blank=True, related_name="order_items")
    product_name = models.CharField("désignation", max_length=160)
    sku = models.CharField("référence", max_length=60)
    quantity = models.PositiveIntegerField("quantité")
    unit_price_cents = models.PositiveIntegerField("prix unitaire TTC", default=0)
    unit_cost_cents = models.PositiveIntegerField("coût unitaire enregistré", null=True, blank=True)

    class Meta:
        verbose_name = "article commandé"
        verbose_name_plural = "articles commandés"

    def __str__(self):
        return f"{self.quantity} × {self.product_name}"

    @property
    def line_total_cents(self):
        return self.quantity * self.unit_price_cents


class OrderStatusHistory(models.Model):
    order = models.ForeignKey(Order, verbose_name="commande", on_delete=models.CASCADE, related_name="status_history")
    old_status = models.CharField("ancien statut", max_length=12, blank=True)
    new_status = models.CharField("nouveau statut", max_length=12, choices=Order.Status.choices)
    note = models.CharField("note", max_length=240, blank=True)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, verbose_name="utilisateur", on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField("date", auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "historique de commande"
        verbose_name_plural = "historiques de commande"

    def __str__(self):
        return f"{self.order.number} · {self.old_status} → {self.new_status}"
